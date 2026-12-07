"""Unified subprocess runtime entrypoint for P1-2 engine, P1-3 MCP takeover, and P1-4 HTTP/SSE."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "backend"

from .browser_engine import BrowserEngine
from .browser_host_p1_4.p1_4_http import (
    BrowserHostP14Runtime,
    NullCdpTransport,
    _P14RequestHandler,
    write_port_file_atomic,
)
from .errors import BrowserEngineError
from .mcp_errors import BrowserToolError
from .p1_3_service import P13BrowserService
from .takeover_notifications import DaemonHttpNotificationSink


class _UnifiedServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        runtime: BrowserHostP14Runtime | None,
    ) -> None:
        self.runtime = runtime
        super().__init__(server_address, handler_cls)


def _make_handler(
    service: P13BrowserService | None,
    engine: BrowserEngine | None = None,
    p1_4: BrowserHostP14Runtime | None = None,
) -> type[BaseHTTPRequestHandler]:
    class _Handler(_P14RequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        @property
        def _runtime(self) -> BrowserHostP14Runtime:  # type: ignore[override]
            if p1_4 is not None:
                return p1_4
            return getattr(self.server, "runtime")

        def _health_payload(self) -> dict[str, Any]:
            if engine is not None:
                payload = dict(engine.health_status())
                if service is not None:
                    payload["p1_3"] = service.health_status()
                if p1_4 is not None:
                    payload["p1_4"] = {"module": "p1_4", "ok": True}
                return payload
            if service is not None:
                return service.health_status()
            return {"state": "ready"}

        def do_GET(self) -> None:  # noqa: N802
            if p1_4 is not None and not self._authorized():
                self._send_json(403, {"code": "auth.proxy_token_invalid", "error": {"code": "auth.proxy_token_invalid", "message": "Invalid proxy token"}})
                return
            path = urlsplit(self.path).path
            if path in ("/health", "/_internal/health", "/api/plugins/browser-host/health"):
                self._send_json(200, self._health_payload())
                return
            if path == "/api/plugins/browser-host/runtime-status":
                status = self._health_payload()
                code = 200 if status.get("state") != "degraded" else 503
                self._send_json(code, status)
                return
            if p1_4 is not None:
                super().do_GET()
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

        def do_POST(self) -> None:  # noqa: N802
            if p1_4 is not None and not self._authorized():
                self._send_json(403, {"code": "auth.proxy_token_invalid", "error": {"code": "auth.proxy_token_invalid", "message": "Invalid proxy token"}})
                return
            parsed = urlsplit(self.path)
            path = parsed.path
            prefix = "/api/plugins/browser-host/sessions/"
            suffix = "/control"
            is_session_control = path.startswith(prefix) and path.endswith(suffix)
            is_flat_control = path == "/api/plugins/browser-host/control"
            if service is not None and (is_session_control or is_flat_control):
                ok, body = self._read_json_body()
                if not ok:
                    return
                if is_session_control:
                    session_id = unquote(path[len(prefix) : -len(suffix)]).strip("/")
                else:
                    query = parse_qs(parsed.query)
                    session_id = (
                        (query.get("session_id") or [None])[0]
                        or (body.get("session_id") if isinstance(body.get("session_id"), str) else None)
                        or ""
                    ).strip()
                if not session_id:
                    self._send_json(400, {"error": {"code": "validation.invalid_input", "message": "Invalid control request"}})
                    return
                try:
                    action = str(body.get("action", ""))
                    note = body.get("note") if isinstance(body.get("note"), str) else None
                    state = service.control(session_id, action=action, note=note)
                    if p1_4 is not None:
                        p1_4.registry.get_or_create(session_id)
                        p1_4.input_service.handle_control(session_id, body)
                    self._send_json(200, state)
                except BrowserToolError as exc:
                    self._send_json(400, exc.to_error_object())
                return
            if p1_4 is not None:
                super().do_POST()
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

    return _Handler


def main(argv: list[str] | None = None) -> int:
    """Run local loopback control server managing P1-2 engine, P1-3 MCP takeover, and P1-4 SSE/input."""
    parser = argparse.ArgumentParser(description="SoiaDeck browser-host subprocess runtime")
    parser.add_argument("--data-dir", default=os.environ.get("PLUGIN_DATA_DIR", "."))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PLUGIN_BIND_PORT", "0")))
    parser.add_argument("--browser-path", default="", help="Optional configured Chromium executable path")
    parser.add_argument("--proxy-mode", default="direct", choices=("direct", "system"))
    parser.add_argument("--notification-url", default="")
    args = parser.parse_args(argv)

    data_root = Path(args.data_dir).resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    host = os.environ.get("PLUGIN_BIND_HOST", "127.0.0.1")
    port_file_env = os.environ.get("PLUGIN_PORT_FILE", "").strip()
    port_file = Path(port_file_env) if port_file_env else None
    proxy_token = os.environ.get("PLUGIN_PROXY_TOKEN", "")

    engine = BrowserEngine(
        data_root=data_root,
        configured_executable=args.browser_path or None,
        proxy_mode=args.proxy_mode,
    )
    try:
        engine.start()
    except BrowserEngineError:
        pass

    sink = DaemonHttpNotificationSink(base_url=args.notification_url) if args.notification_url else None
    service = P13BrowserService(notification_sink=sink)
    p1_4 = BrowserHostP14Runtime(
        NullCdpTransport(),
        data_dir=data_root,
        proxy_token=proxy_token,
    )
    server = _UnifiedServer((host, int(args.port)), _make_handler(service, engine, p1_4), p1_4)
    port = int(server.server_address[1])
    if port_file is not None:
        write_port_file_atomic(port_file, port)
    print(json.dumps({"event": "ready", "port": port, "health": engine.health_status()}), flush=True)

    def _handle_signal(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        p1_4.close()
        service.stop()
        engine.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
