"""Pure-stdlib HTTP and SSE server for the ios-simulator plugin API contract."""

from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import selectors
import socket
import threading
import time
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .errors import SimulatorError
from .session_manager import SimulatorSessionManager
from .takeover_notifications import TakeoverNotificationBridge
from .takeover_state import TakeoverStateMachine

API_PREFIX = "/api/plugins/ios-simulator"
MAX_BODY_BYTES = 128 * 1024
DEFAULT_HEARTBEAT_S = 10.0
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SESSION_ROUTE_RE = re.compile(
    r"^/api/plugins/ios-simulator/sessions/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/(state|stream|device|input|device-action|capture|control|logs)$"
)


def format_sse_event(event_name: str, data: dict[str, Any], *, event_id: int | None = None) -> bytes:
    lines: list[str] = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_name}")
    lines.append(f"data: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}")
    return ("\n".join(lines) + "\n\n").encode("utf-8")


def write_port_file_atomic(port_file: Path, port: int) -> None:
    port_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = port_file.with_name(f".{port_file.name}.{os.getpid()}.tmp")
    payload = json.dumps({"port": int(port)}).encode("utf-8") + b"\n"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        view = memoryview(payload)
        sent = 0
        while sent < len(payload):
            sent += os.write(fd, view[sent:])
    finally:
        os.close(fd)
    os.replace(tmp, port_file)


class IosSimHttpRuntime:
    """Shared runtime dependencies injected into the HTTP request handler."""

    def __init__(
        self,
        *,
        manager: SimulatorSessionManager,
        takeover: TakeoverStateMachine,
        notifications: TakeoverNotificationBridge,
        proxy_token: str = "",
        heartbeat_s: float = DEFAULT_HEARTBEAT_S,
    ) -> None:
        self.manager = manager
        self.takeover = takeover
        self.notifications = notifications
        self.proxy_token = proxy_token.strip()
        self.heartbeat_s = max(0.2, float(heartbeat_s))
        self.shutdown_event = threading.Event()


class IosSimThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        runtime: IosSimHttpRuntime,
    ) -> None:
        self.runtime = runtime
        super().__init__(server_address, handler_cls)


def _error_payload(code: str, message: str, *, details: dict[str, Any] | None = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if details:
        err["details"] = dict(details)
    out: dict[str, Any] = {"code": code, "error": err}
    if details:
        out["details"] = dict(details)
    return out


class IosSimRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        del format, args

    @property
    def _rt(self) -> IosSimHttpRuntime:
        return self.server.runtime  # type: ignore[attr-defined]

    def _authorized(self) -> bool:
        expected = self._rt.proxy_token
        if not expected:
            return False
        values = self.headers.get_all("X-SoiaDeck-Proxy-Token")
        if not values or len(values) != 1:
            return False
        provided = values[0].strip()
        return bool(provided) and hmac.compare_digest(provided, expected)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)
        self.wfile.flush()

    def _read_json_body(self) -> tuple[bool, dict[str, Any]]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send_json(400, _error_payload("request.invalid_payload", "Invalid Content-Length"))
            return False, {}
        if length < 0 or length > MAX_BODY_BYTES:
            self._send_json(413, _error_payload("request.payload_too_large", "Payload exceeds limit"))
            return False, {}
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw.strip():
            return True, {}
        try:
            decoded = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, _error_payload("request.invalid_payload", "Malformed JSON body"))
            return False, {}
        if not isinstance(decoded, dict):
            self._send_json(400, _error_payload("request.invalid_payload", "JSON body must be an object"))
            return False, {}
        return True, decoded

    def _peer_closed(self) -> bool:
        sock = getattr(self, "connection", None)
        if sock is None:
            return True
        sel = selectors.DefaultSelector()
        try:
            sel.register(sock, selectors.EVENT_READ)
            if not sel.select(timeout=0):
                return False
            return sock.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True
        finally:
            try:
                sel.close()
            except OSError:
                pass

    def _handle_stream(self, session_id: str) -> None:
        if not _SESSION_ID_RE.match(session_id):
            self._send_json(400, _error_payload("request.invalid_payload", "Invalid session_id"))
            return
        sub_id, slot, _initial_queue = self._rt.manager.subscribe_stream(session_id)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            last_emit = time.monotonic()
            for st_payload in self._rt.manager.drain_state_events(session_id, sub_id):
                self.wfile.write(format_sse_event("state", st_payload))
                self.wfile.flush()
                last_emit = time.monotonic()
            while not self._rt.shutdown_event.is_set():
                if self._peer_closed():
                    break
                for st_payload in self._rt.manager.drain_state_events(session_id, sub_id):
                    self.wfile.write(format_sse_event("state", st_payload))
                    self.wfile.flush()
                    last_emit = time.monotonic()
                remaining = max(0.05, self._rt.heartbeat_s - (time.monotonic() - last_emit))
                frame = slot.take_next(timeout_s=min(0.25, remaining))
                if self._rt.shutdown_event.is_set():
                    break
                if frame is not None:
                    self.wfile.write(format_sse_event("frame", frame.to_event_dict(), event_id=frame.seq))
                    self.wfile.flush()
                    last_emit = time.monotonic()
                    continue
                pending_states = self._rt.manager.drain_state_events(session_id, sub_id)
                if pending_states:
                    for st_payload in pending_states:
                        self.wfile.write(format_sse_event("state", st_payload))
                    self.wfile.flush()
                    last_emit = time.monotonic()
                    continue
                if time.monotonic() - last_emit >= self._rt.heartbeat_s:
                    self.wfile.write(format_sse_event("heartbeat", {"ts": int(time.time())}))
                    self.wfile.flush()
                    last_emit = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self._rt.manager.unsubscribe_stream(session_id, sub_id)

    def _handle_control(self, session_id: str, body: dict[str, Any]) -> None:
        action = str(body.get("action") or "").strip().lower()
        note = body.get("note") if isinstance(body.get("note"), str) else None
        if action == "takeover":
            self._rt.takeover.enter_takeover(session_id, by="http", reason=note or "manual")
        elif action == "handback":
            self._rt.takeover.handback(session_id, note=note)
            self._rt.notifications.resolve_takeover_required(session_id, resolution="handed_back")
        elif action == "cancel_wait":
            self._rt.takeover.cancel_wait(session_id)
            self._rt.notifications.resolve_takeover_required(session_id, resolution="cancelled")
        else:
            self._send_json(400, _error_payload("validation.invalid_input", f"Unsupported control action: {action}"))
            return
        snap = self._rt.manager.publish_session_state(session_id)
        self._send_json(200, snap)

    def do_GET(self) -> None:  # noqa: N802
        if not self._authorized():
            self._send_json(403, _error_payload("auth.proxy_token_invalid", "Invalid plugin token"))
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path in ("/", "/health", "/_internal/health", f"{API_PREFIX}/health"):
            self._send_json(200, self._rt.manager.health_payload())
            return
        if path == f"{API_PREFIX}/runtime-status":
            self._send_json(200, self._rt.manager.runtime_status())
            return
        if path == f"{API_PREFIX}/devices":
            refresh = (query.get("refresh") or ["0"])[0] in ("1", "true", "yes")
            self._send_json(200, self._rt.manager.list_devices(refresh=refresh))
            return
        if path == f"{API_PREFIX}/stream":
            sid = ((query.get("session_id") or ["default"])[0] or "default").strip()
            self._handle_stream(sid)
            return

        match = _SESSION_ROUTE_RE.match(path)
        if match:
            sid, route = match.group(1), match.group(2)
            if route == "state":
                self._send_json(200, self._rt.manager.get_session_state(sid))
                return
            if route == "stream":
                self._handle_stream(sid)
                return
            if route == "logs":
                last = (query.get("last") or ["30s"])[0]
                limit_raw = (query.get("limit") or ["100"])[0]
                predicate = (query.get("predicate") or [None])[0]
                try:
                    res = self._rt.manager.read_logs(sid, last=last, limit=limit_raw, predicate=predicate)
                    self._send_json(200, res)
                except SimulatorError as exc:
                    self._send_json(exc.http_status, exc.to_http_payload())
                return
        self._send_json(404, _error_payload("resource.not_found", "Route not found"))

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            self._send_json(403, _error_payload("auth.proxy_token_invalid", "Invalid plugin token"))
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        ok, body = self._read_json_body()
        if not ok:
            return

        if path == "/_internal/config":
            settings = body.get("settings")
            applied = self._rt.manager.apply_settings(settings) if isinstance(settings, dict) else {}
            self._send_json(200, {"ok": True, "applied": applied})
            return

        if path == f"{API_PREFIX}/control":
            sid = (
                (query.get("session_id") or [None])[0]
                or (body.get("session_id") if isinstance(body.get("session_id"), str) else None)
                or ""
            ).strip()
            if not sid or not _SESSION_ID_RE.match(sid):
                self._send_json(400, _error_payload("validation.invalid_input", "Valid session_id is required"))
                return
            self._handle_control(sid, body)
            return

        match = _SESSION_ROUTE_RE.match(path)
        if not match:
            self._send_json(404, _error_payload("resource.not_found", "Route not found"))
            return
        sid, route = match.group(1), match.group(2)
        try:
            if route == "device":
                action = str(body.get("action") or "")
                udid = body.get("udid") if isinstance(body.get("udid"), str) else None
                session_title = body.get("session_title") if isinstance(body.get("session_title"), str) else None
                res = self._rt.manager.device_operation(sid, action=action, udid=udid, session_title=session_title)
                self._send_json(200, res)
                return
            if route == "input":
                res = self._rt.manager.handle_human_input(sid, body)
                self._send_json(200, res)
                return
            if route == "device-action":
                res = self._rt.manager.handle_device_action(sid, body, from_agent=False)
                self._send_json(200, res)
                return
            if route == "capture":
                action = str(body.get("action") or "").strip().lower()
                if action == "screenshot":
                    annotations = body.get("annotations") if isinstance(body.get("annotations"), list) else []
                    note = body.get("note") if isinstance(body.get("note"), str) else None
                    self._send_json(200, self._rt.manager.capture_screenshot(sid, annotations=annotations, note=note))
                    return
                if action == "record_start":
                    self._send_json(200, self._rt.manager.start_recording(sid))
                    return
                if action == "record_stop":
                    self._send_json(200, self._rt.manager.stop_recording(sid))
                    return
                self._send_json(400, _error_payload("request.invalid_payload", f"Unsupported capture action: {action}"))
                return
            if route == "control":
                self._handle_control(sid, body)
                return
        except SimulatorError as exc:
            self._send_json(exc.http_status, exc.to_http_payload())
            return

        self._send_json(404, _error_payload("resource.not_found", "Route not found"))
