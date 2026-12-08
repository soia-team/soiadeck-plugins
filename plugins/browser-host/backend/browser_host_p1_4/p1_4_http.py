"""Standalone pure-stdlib HTTP and SSE server for P1-4 browser host routes."""

from __future__ import annotations

import hmac
import http.server
import json
import logging
import os
import re
import selectors
import socket
import socketserver
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from .cdp_channel import CdpCommandError, CdpTimeoutError, CdpTransportPort
from .clear_data import BrowserDataCleaner, BrowserHistoryStore
from .input_control import BrowserSessionState, InputControlService, SessionRegistry
from .screencast_stream import DEFAULT_KEEPALIVE_S, ScreencastRelay, format_sse_event

_LOG = logging.getLogger("browser_host.p1_4.http")

API_PREFIX = "/api/plugins/browser-host"
MAX_BODY_BYTES = 256 * 1024
VIEWPORT_MIN_WIDTH = 320
VIEWPORT_MAX_WIDTH = 2560
VIEWPORT_MIN_HEIGHT = 240
VIEWPORT_MAX_HEIGHT = 1600
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_SESSION_ROUTE_RE = re.compile(
    r"^/api/plugins/browser-host/sessions/([A-Za-z0-9][A-Za-z0-9._-]{0,63})/(stream|navigate|input|control|context-menu|viewport|localhost-exemptions|history/clear|login-data/clear)$"
)


class NullCdpTransport:
    """Fail-closed transport used when no CDP pipe has been attached yet."""

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        cdp_session_id: str | None = None,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        del params, cdp_session_id, timeout_s
        raise CdpCommandError(method, -1, f"CDP pipe is not attached for {method}")

    def subscribe_event(self, method: str, callback) -> Any:
        del method, callback
        return lambda: None

    def handle_localhost_exemption(self, session_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Validate and grant/revoke a strict per-session single-port loopback exemption."""
        body_sid = body.get("session_id")
        if body_sid is not None and (not isinstance(body_sid, str) or body_sid.strip() != session_id):
            return 400, _error_payload("request.invalid_body", "exemption body session_id does not match route session_id")

        action = str(body.get("action") or "grant").strip().lower()
        if action not in ("grant", "revoke"):
            return 400, _error_payload("request.invalid_body", "exemption action must be grant or revoke")

        raw_url = body.get("url")
        raw_host = body.get("host")
        raw_port = body.get("port")
        if raw_url is not None and not isinstance(raw_url, str):
            return 400, _error_payload("request.invalid_body", "exemption url must be a string")
        if raw_host is not None and not isinstance(raw_host, str):
            return 400, _error_payload("request.invalid_body", "exemption host must be a string")
        if raw_port is not None and (isinstance(raw_port, bool) or not isinstance(raw_port, int)):
            return 400, _error_payload("request.invalid_body", "exemption port must be an integer")

        raw_extra_ports = body.get("protected_ports")
        extra_ports: list[int] = []
        if raw_extra_ports is not None:
            if not isinstance(raw_extra_ports, list):
                return 400, _error_payload("request.invalid_body", "protected_ports must be an integer array")
            for item in raw_extra_ports:
                if isinstance(item, bool) or not isinstance(item, int) or not (1 <= item <= 65535):
                    return 400, _error_payload("request.invalid_body", "protected_ports contains an invalid port")
                extra_ports.append(int(item))

        state = self.registry.get_or_create(session_id)
        try:
            if self._exemption_handler is not None:
                res = self._exemption_handler(
                    session_id=session_id,
                    action=action,
                    url=raw_url,
                    host=raw_host,
                    port=raw_port,
                    protected_ports=tuple(extra_ports),
                )
            elif self._security_policy is not None:
                if action == "grant":
                    chost, cport, origin = self._security_policy.grant_localhost_exemption(
                        session_id,
                        raw_url=raw_url,
                        host=raw_host,
                        port=raw_port,
                        extra_protected_ports=tuple(extra_ports),
                    )
                    res = {
                        "ok": True,
                        "action": "grant",
                        "session_id": session_id,
                        "host": chost,
                        "port": cport,
                        "origin": origin,
                    }
                else:
                    if raw_url is None and raw_host is None and raw_port is None:
                        revoked_count = self._security_policy.revoke_session_exemptions(session_id)
                        res = {"ok": True, "action": "revoke", "session_id": session_id, "revoked_count": revoked_count}
                    else:
                        removed = self._security_policy.revoke_localhost_exemption(
                            session_id, raw_url=raw_url, host=raw_host, port=raw_port
                        )
                        res = {"ok": True, "action": "revoke", "session_id": session_id, "revoked": removed}
            else:
                return 503, _error_payload("browser.plugin_unavailable", "Exemption handler is unavailable")
        except Exception as exc:  # noqa: BLE001 - map policy denials cleanly
            err_code = getattr(exc, "code", None) or "browser.url_blocked"
            msg = getattr(exc, "message", None) or str(exc) or "Target cannot be exempted"
            raw_details = getattr(exc, "details", None)
            err_details = dict(raw_details) if isinstance(raw_details, dict) else {"exemptable": False}
            if err_code in ("url_invalid", "invalid_url"):
                return 400, _error_payload("request.invalid_body", msg, details=err_details)
            wire_code = f"browser.{err_code}" if not str(err_code).startswith("browser.") else str(err_code)
            return 403, _error_payload(wire_code, msg, details=err_details)

        if action == "grant":
            state.error_code = ""
            state.error_url = ""
            state.error_exemptable = False
            state.updated_at = int(time.time())
            self.relay.publish_state(session_id, state.to_state_event())
        return 200, res

    def close(self) -> None:
        return None


class BrowserHostP14Runtime:
    """Wire CDP transport, session registry, screencast relay, input, and cleaners."""

    def __init__(
        self,
        transport: CdpTransportPort,
        *,
        data_dir: Path,
        profiles_root: Path | None = None,
        proxy_token: str = "",
        keepalive_s: float = DEFAULT_KEEPALIVE_S,
        registry: SessionRegistry | None = None,
        navigate_handler: Callable[[str, str, str | None, int, int], dict[str, Any]] | None = None,
        session_tab_ensurer: Callable[[str, BrowserSessionState], None] | None = None,
        config_handler: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        exemption_handler: Callable[..., dict[str, Any]] | None = None,
        security_policy: Any | None = None,
    ) -> None:
        self.transport = transport
        self.data_dir = Path(data_dir)
        self.profiles_root = Path(profiles_root) if profiles_root is not None else (self.data_dir / "profiles")
        self.proxy_token = proxy_token.strip()
        self.keepalive_s = max(0.05, float(keepalive_s))
        self.shutdown_event = threading.Event()
        self.registry = registry or SessionRegistry()
        self.history_store = BrowserHistoryStore(self.data_dir)
        self._navigate_handler = navigate_handler
        self._session_tab_ensurer = session_tab_ensurer
        self._config_handler = config_handler
        self._exemption_handler = exemption_handler
        self._security_policy = security_policy
        self.relay = ScreencastRelay(self.transport, session_lookup=self.registry.get)
        self.input_service = InputControlService(
            self.transport,
            self.registry,
            on_state_change=self.relay.publish_state,
        )
        self.cleaner = BrowserDataCleaner(
            self.transport,
            self.registry,
            self.history_store,
            self.profiles_root,
            on_state_change=self.relay.publish_state,
        )

    def ensure_session_attached(self, session_id: str) -> BrowserSessionState:
        """Ensure session state exists and attach a live Chromium tab when available."""
        state = self.registry.get_or_create(session_id)
        if self._session_tab_ensurer is not None:
            try:
                self._session_tab_ensurer(session_id, state)
            except Exception as exc:  # noqa: BLE001 - report degraded stream cleanly
                _LOG.warning("session_tab_attach_failed session=%s error=%s", session_id, type(exc).__name__)
        return state

    def apply_config(self, body: dict[str, Any]) -> dict[str, Any]:
        """Forward runtime configuration update if configured."""
        if self._config_handler is not None:
            return self._config_handler(body)
        return {"ok": True}

    def handle_navigate(self, session_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Execute validated session navigation (goto/back/forward/reload/stop) and push SSE state."""
        action = str(body.get("action") or ("goto" if body.get("url") else "")).strip()
        if action not in ("goto", "back", "forward", "reload", "stop"):
            return 400, _error_payload("request.invalid_payload", f"Unsupported navigate action: {action}")
        raw_url = body.get("url")
        target_url: str | None = None
        if action == "goto":
            if not isinstance(raw_url, str) or not raw_url.strip():
                return 400, _error_payload("request.invalid_payload", "URL is required for goto navigation")
            target_url = raw_url.strip()

        state = self.registry.get_or_create(session_id)
        state.error_code = ""
        state.error_url = ""
        state.error_exemptable = False
        try:
            if self._navigate_handler is not None:
                res = self._navigate_handler(
                    session_id,
                    action,
                    target_url,
                    max(320, int(state.viewport_width)),
                    max(240, int(state.viewport_height)),
                )
            else:
                self.ensure_session_attached(session_id)
                if action == "goto":
                    assert target_url is not None
                    parsed = urlsplit(target_url)
                    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
                        return 403, _error_payload("browser.url_blocked", "Blocked non-http navigation URL")
                    self.transport.call("Page.navigate", {"url": target_url}, cdp_session_id=state.cdp_session_id)
                    res = {"url": target_url, "title": state.title}
                elif action == "reload":
                    self.transport.call("Page.reload", {"ignoreCache": False}, cdp_session_id=state.cdp_session_id)
                    res = {}
                elif action == "stop":
                    self.transport.call("Page.stopLoading", {}, cdp_session_id=state.cdp_session_id)
                    res = {}
                else:
                    hist = self.transport.call("Page.getNavigationHistory", {}, cdp_session_id=state.cdp_session_id)
                    entries = hist.get("entries") or []
                    cur_idx = int(hist.get("currentIndex") or 0)
                    target_idx = cur_idx - 1 if action == "back" else cur_idx + 1
                    if not isinstance(entries, list) or not (0 <= target_idx < len(entries)):
                        return 409, _error_payload("browser.nav_unavailable", "Navigation history boundary reached")
                    self.transport.call(
                        "Page.navigateToHistoryEntry",
                        {"entryId": entries[target_idx].get("id")},
                        cdp_session_id=state.cdp_session_id,
                    )
                    res = {
                        "url": str(entries[target_idx].get("url") or state.url),
                        "title": str(entries[target_idx].get("title") or state.title),
                        "can_go_back": target_idx > 0,
                        "can_go_forward": target_idx + 1 < len(entries),
                    }
        except CdpTimeoutError as exc:
            return 504, _error_payload("cdp.timeout", str(exc))
        except CdpCommandError as exc:
            return 502, _error_payload("cdp.command_failed", str(exc))
        except Exception as exc:  # noqa: BLE001 - map BrowserEngineError/runtime errors cleanly
            err_code = getattr(exc, "code", None) or "browser.navigation_failed"
            msg = getattr(exc, "message", None) or str(exc) or "Navigation failed"
            raw_details = getattr(exc, "details", None)
            err_details = dict(raw_details) if isinstance(raw_details, dict) else {}
            if err_code in ("url_blocked", "cert_error", "dns_rebinding_blocked"):
                wire_code = f"browser.{err_code}" if not str(err_code).startswith("browser.") else str(err_code)
                if target_url and "url" not in err_details:
                    err_details["url"] = target_url
                exemptable = bool(err_details.get("exemptable"))
                state.error_code = wire_code
                state.error_url = str(err_details.get("url") or target_url or "")
                state.error_exemptable = exemptable
                state.updated_at = int(time.time())
                self.relay.publish_state(session_id, state.to_state_event())
                return 403, _error_payload(wire_code, msg, details=err_details)
            if err_code in ("url_invalid", "invalid_url"):
                return 400, _error_payload("request.invalid_payload", msg)
            if err_code in ("browser.nav_unavailable", "busy"):
                return 409, _error_payload(str(err_code), msg)
            if err_code in ("browser.runtime_not_found", "browser.runtime_incompatible"):
                return 503, _error_payload(str(err_code), msg)
            return 502, _error_payload("browser.navigation_failed", msg)

        if isinstance(res.get("cdp_session_id"), str) and res["cdp_session_id"]:
            state.cdp_session_id = res["cdp_session_id"]
        if isinstance(res.get("url"), str) and res["url"]:
            state.url = res["url"]
        if isinstance(res.get("title"), str):
            state.title = res["title"]
        if isinstance(res.get("can_go_back"), bool):
            state.can_go_back = res["can_go_back"]
        if isinstance(res.get("can_go_forward"), bool):
            state.can_go_forward = res["can_go_forward"]
        state.updated_at = int(time.time())
        snap = state.to_state_event()
        self.relay.publish_state(session_id, snap)
        if action == "goto" and state.url.startswith(("http://", "https://")):
            self.history_store.record_visit(state.url, state.title)
        return 200, {"ok": True, "action": action, "session_id": session_id, "state": snap}

    def handle_viewport(self, session_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Validate bounds, update Chromium viewport idempotently, and push SSE state + fresh frame."""
        body_sid = body.get("session_id")
        if body_sid is not None and (not isinstance(body_sid, str) or body_sid.strip() != session_id):
            return 400, _error_payload("request.invalid_body", "viewport body session_id does not match route session_id")

        width = body.get("width")
        height = body.get("height")
        if (
            isinstance(width, bool)
            or not isinstance(width, int)
            or isinstance(height, bool)
            or not isinstance(height, int)
        ):
            return 400, _error_payload("request.invalid_body", "viewport width and height must be integers")
        if not (VIEWPORT_MIN_WIDTH <= width <= VIEWPORT_MAX_WIDTH) or not (
            VIEWPORT_MIN_HEIGHT <= height <= VIEWPORT_MAX_HEIGHT
        ):
            return 400, _error_payload("request.invalid_body", "viewport dimensions are out of allowed bounds")

        state = self.registry.get(session_id)
        if state is None:
            return 404, _error_payload("resource.not_found", "Unknown browser session")

        if state.viewport_width == width and state.viewport_height == height:
            return 200, {
                "ok": True,
                "width": width,
                "height": height,
                "unchanged": True,
                "state": state.to_state_event(),
            }

        if state.cdp_session_id is not None:
            try:
                self.transport.call(
                    "Emulation.setDeviceMetricsOverride",
                    {
                        "width": width,
                        "height": height,
                        "deviceScaleFactor": 1,
                        "mobile": False,
                    },
                    cdp_session_id=state.cdp_session_id,
                    timeout_s=3.0,
                )
            except CdpTimeoutError as exc:
                return 504, _error_payload("cdp.timeout", str(exc))
            except CdpCommandError as exc:
                return 502, _error_payload("cdp.command_failed", str(exc))

        state.viewport_width = width
        state.viewport_height = height
        state.updated_at = int(time.time())
        snap = state.to_state_event()
        self.relay.publish_state(session_id, snap)
        self.relay.refresh_viewport_frame(
            session_id,
            width=width,
            height=height,
            cdp_session_id=state.cdp_session_id,
        )
        return 200, {
            "ok": True,
            "width": width,
            "height": height,
            "unchanged": False,
            "state": snap,
        }

    def handle_localhost_exemption(self, session_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Validate and grant/revoke a strict per-session single-port loopback exemption."""
        body_sid = body.get("session_id")
        if body_sid is not None and (not isinstance(body_sid, str) or body_sid.strip() != session_id):
            return 400, _error_payload("request.invalid_body", "exemption body session_id does not match route session_id")

        action = str(body.get("action") or "grant").strip().lower()
        if action not in ("grant", "revoke"):
            return 400, _error_payload("request.invalid_body", "exemption action must be grant or revoke")

        raw_url = body.get("url")
        raw_host = body.get("host")
        raw_port = body.get("port")
        if raw_url is not None and not isinstance(raw_url, str):
            return 400, _error_payload("request.invalid_body", "exemption url must be a string")
        if raw_host is not None and not isinstance(raw_host, str):
            return 400, _error_payload("request.invalid_body", "exemption host must be a string")
        if raw_port is not None and (isinstance(raw_port, bool) or not isinstance(raw_port, int)):
            return 400, _error_payload("request.invalid_body", "exemption port must be an integer")

        raw_extra_ports = body.get("protected_ports")
        extra_ports: list[int] = []
        if raw_extra_ports is not None:
            if not isinstance(raw_extra_ports, list):
                return 400, _error_payload("request.invalid_body", "protected_ports must be an integer array")
            for item in raw_extra_ports:
                if isinstance(item, bool) or not isinstance(item, int) or not (1 <= item <= 65535):
                    return 400, _error_payload("request.invalid_body", "protected_ports contains an invalid port")
                extra_ports.append(int(item))

        state = self.registry.get_or_create(session_id)
        try:
            if self._exemption_handler is not None:
                res = self._exemption_handler(
                    session_id=session_id,
                    action=action,
                    url=raw_url,
                    host=raw_host,
                    port=raw_port,
                    protected_ports=tuple(extra_ports),
                )
            elif self._security_policy is not None:
                if action == "grant":
                    chost, cport, origin = self._security_policy.grant_localhost_exemption(
                        session_id,
                        raw_url=raw_url,
                        host=raw_host,
                        port=raw_port,
                        extra_protected_ports=tuple(extra_ports),
                    )
                    res = {
                        "ok": True,
                        "action": "grant",
                        "session_id": session_id,
                        "host": chost,
                        "port": cport,
                        "origin": origin,
                    }
                else:
                    if raw_url is None and raw_host is None and raw_port is None:
                        revoked_count = self._security_policy.revoke_session_exemptions(session_id)
                        res = {"ok": True, "action": "revoke", "session_id": session_id, "revoked_count": revoked_count}
                    else:
                        removed = self._security_policy.revoke_localhost_exemption(
                            session_id, raw_url=raw_url, host=raw_host, port=raw_port
                        )
                        res = {"ok": True, "action": "revoke", "session_id": session_id, "revoked": removed}
            else:
                return 503, _error_payload("browser.plugin_unavailable", "Exemption handler is unavailable")
        except Exception as exc:  # noqa: BLE001 - map policy denials cleanly
            err_code = getattr(exc, "code", None) or "browser.url_blocked"
            msg = getattr(exc, "message", None) or str(exc) or "Target cannot be exempted"
            raw_details = getattr(exc, "details", None)
            err_details = dict(raw_details) if isinstance(raw_details, dict) else {"exemptable": False}
            if err_code in ("url_invalid", "invalid_url"):
                return 400, _error_payload("request.invalid_body", msg, details=err_details)
            wire_code = f"browser.{err_code}" if not str(err_code).startswith("browser.") else str(err_code)
            return 403, _error_payload(wire_code, msg, details=err_details)

        if action == "grant":
            state.error_code = ""
            state.error_url = ""
            state.error_exemptable = False
            state.updated_at = int(time.time())
            self.relay.publish_state(session_id, state.to_state_event())
        return 200, res

    def close(self) -> None:
        self.shutdown_event.set()
        self.relay.close()
        self.transport.close()


class _P14ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[http.server.BaseHTTPRequestHandler],
        runtime: BrowserHostP14Runtime,
    ) -> None:
        self.runtime = runtime
        super().__init__(server_address, handler_cls)


def _error_payload(code: str, message: str, *, details: dict[str, Any] | None = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if details:
        err["details"] = dict(details)
    return {"code": code, "error": err}


class _P14RequestHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - BaseHTTPRequestHandler API
        del format, args

    @property
    def _runtime(self) -> BrowserHostP14Runtime:
        return self.server.runtime  # type: ignore[attr-defined]

    def _authorized(self) -> bool:
        expected = self._runtime.proxy_token
        if not expected:
            return True
        provided = (self.headers.get("X-SoiaDeck-Proxy-Token") or "").strip()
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

    def _resolve_route(
        self, path: str, query: dict[str, list[str]], body: dict[str, Any] | None = None
    ) -> tuple[str | None, str | None]:
        matched = _SESSION_ROUTE_RE.match(path)
        if matched:
            return matched.group(2), matched.group(1)
        if not path.startswith(API_PREFIX + "/"):
            return None, None
        action = path[len(API_PREFIX) + 1 :]
        if action not in {"stream", "navigate", "input", "control", "context-menu", "history/clear", "login-data/clear"}:
            return None, None
        sid = (query.get("session_id") or [None])[0]
        if not sid and isinstance(body, dict):
            raw_sid = body.get("session_id")
            if isinstance(raw_sid, str) and raw_sid.strip():
                sid = raw_sid.strip()
        return action, (sid or "default")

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

    def _handle_stream(self, session_id: str, query: dict[str, list[str]]) -> None:
        if not _SESSION_ID_RE.match(session_id):
            self._send_json(400, _error_payload("request.invalid_payload", "Invalid session_id"))
            return
        tier = (query.get("tier") or ["desktop"])[0]
        if tier not in ("desktop", "mobile"):
            tier = "desktop"
        state = self._runtime.ensure_session_attached(session_id)
        sub_id, slot, _, _started_ok = self._runtime.relay.subscribe(session_id, tier_name=tier)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            self.wfile.write(format_sse_event("state", state.to_state_event()))
            self.wfile.flush()
            last_emit = time.monotonic()
            keepalive_s = self._runtime.keepalive_s
            while not self._runtime.shutdown_event.is_set():
                if self._peer_closed():
                    break
                pending_states = self._runtime.relay.drain_states(session_id, sub_id)
                for st_payload in pending_states:
                    self.wfile.write(format_sse_event("state", st_payload))
                    self.wfile.flush()
                    last_emit = time.monotonic()
                remaining = max(0.05, keepalive_s - (time.monotonic() - last_emit))
                frame = slot.take_next(timeout_s=min(0.25, remaining))
                if self._runtime.shutdown_event.is_set():
                    break
                if frame is not None:
                    meta = frame.metadata if isinstance(frame.metadata, dict) else {}
                    cur_state = self._runtime.registry.get(session_id)
                    raw_w = frame.width if frame.width is not None else meta.get("deviceWidth")
                    raw_h = frame.height if frame.height is not None else meta.get("deviceHeight")
                    frame_w = (
                        int(raw_w)
                        if isinstance(raw_w, (int, float)) and raw_w > 0
                        else (cur_state.viewport_width if cur_state is not None else None)
                    )
                    frame_h = (
                        int(raw_h)
                        if isinstance(raw_h, (int, float)) and raw_h > 0
                        else (cur_state.viewport_height if cur_state is not None else None)
                    )
                    frame_payload: dict[str, Any] = {
                        "seq": frame.seq,
                        "format": frame.fmt,
                        "data": frame.data_b64,
                        "metadata": meta,
                        "dropped_before": frame.dropped_before,
                    }
                    if frame_w is not None and frame_h is not None:
                        frame_payload["width"] = frame_w
                        frame_payload["height"] = frame_h
                        frame_payload["viewport_width"] = frame_w
                        frame_payload["viewport_height"] = frame_h
                    self.wfile.write(
                        format_sse_event(
                            "frame",
                            frame_payload,
                            event_id=frame.seq,
                        )
                    )
                    self.wfile.flush()
                    last_emit = time.monotonic()
                    continue
                pending_states = self._runtime.relay.drain_states(session_id, sub_id)
                if pending_states:
                    for st_payload in pending_states:
                        self.wfile.write(format_sse_event("state", st_payload))
                    self.wfile.flush()
                    last_emit = time.monotonic()
                    continue
                if time.monotonic() - last_emit >= keepalive_s:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    last_emit = time.monotonic()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self._runtime.relay.unsubscribe(session_id, sub_id)

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlsplit(self.path)
        path = parsed.path
        if not self._authorized():
            self._send_json(403, _error_payload("auth.proxy_token_invalid", "Invalid proxy token"))
            return
        if path == "/_internal/health":
            self._send_json(200, {"ok": True, "plugin_id": "browser-host", "module": "p1_4"})
            return
        query = parse_qs(parsed.query)
        action, sid = self._resolve_route(path, query)
        if action == "stream" and sid is not None:
            self._handle_stream(sid, query)
            return
        self._send_json(404, _error_payload("request.not_found", "Route not found"))

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urlsplit(self.path)
        path = parsed.path
        if not self._authorized():
            self._send_json(403, _error_payload("auth.proxy_token_invalid", "Invalid proxy token"))
            return
        ok, body = self._read_json_body()
        if not ok:
            return
        if path == "/_internal/config":
            try:
                res = self._runtime.apply_config(body)
            except Exception as exc:  # noqa: BLE001
                self._send_json(500, _error_payload("internal_error", str(exc)))
                return
            self._send_json(200, res)
            return
        query = parse_qs(parsed.query)
        action, sid = self._resolve_route(path, query, body)
        if action is None or sid is None:
            self._send_json(404, _error_payload("request.not_found", "Route not found"))
            return
        if not _SESSION_ID_RE.match(sid):
            self._send_json(400, _error_payload("request.invalid_payload", "Invalid session_id"))
            return
        if action == "navigate":
            status, payload = self._runtime.handle_navigate(sid, body)
            self._send_json(status, payload)
            return
        if action == "input":
            existing = self._runtime.registry.get(sid)
            if existing is not None and existing.mode == "human_takeover" and existing.cdp_session_id is None:
                self._runtime.ensure_session_attached(sid)
            status, payload = self._runtime.input_service.handle_input(sid, body)
            self._send_json(status, payload)
            return
        if action == "control":
            status, payload = self._runtime.input_service.handle_control(sid, body)
            self._send_json(status, payload)
            return
        if action == "context-menu":
            existing = self._runtime.registry.get(sid)
            if existing is not None and existing.cdp_session_id is None:
                self._runtime.ensure_session_attached(sid)
            status, payload = self._runtime.input_service.handle_context_menu(sid, body)
            self._send_json(status, payload)
            return
        if action == "viewport":
            status, payload = self._runtime.handle_viewport(sid, body)
            self._send_json(status, payload)
            return
        if action == "localhost-exemptions":
            status, payload = self._runtime.handle_localhost_exemption(sid, body)
            self._send_json(status, payload)
            return
        if action == "history/clear":
            status, payload = self._runtime.cleaner.clear_history()
            self._send_json(status, payload)
            return
        if action == "login-data/clear":
            profile_id = str(body.get("profile_id") or "default")
            confirmed = body.get("confirmed") is True
            status, payload = self._runtime.cleaner.clear_login_data(
                profile_id=profile_id, confirmed=confirmed
            )
            self._send_json(status, payload)
            return
        self._send_json(404, _error_payload("request.not_found", "Route not found"))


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


def start_p1_4_http_server(
    runtime: BrowserHostP14Runtime,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    port_file: Path | None = None,
) -> tuple[_P14ThreadingHTTPServer, threading.Thread]:
    """Bind the P1-4 HTTP/SSE server, write optional port file, and start serving."""
    server = _P14ThreadingHTTPServer((host, port), _P14RequestHandler, runtime)
    if port_file is not None:
        write_port_file_atomic(port_file, server.server_port)
    thread = threading.Thread(
        target=server.serve_forever,
        name="browser-host-p1-4-http",
        daemon=True,
    )
    thread.start()
    _LOG.info("p1_4_http_started host=%s port=%d", host, server.server_port)
    return server, thread
