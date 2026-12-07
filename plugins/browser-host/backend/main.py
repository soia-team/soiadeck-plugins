"""Subprocess runtime entrypoint for official SoiaDeck browser-host plugin."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
import sys
import threading
from typing import Any
from urllib.parse import unquote

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "backend"

from .browser_engine import BrowserEngine
from .errors import BrowserEngineError
from .mcp_errors import BrowserToolError
from .p1_3_service import P13BrowserService
from .takeover_notifications import DaemonHttpNotificationSink


def _make_handler(
    service: P13BrowserService | None,
    engine: BrowserEngine | None = None,
) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _health_payload(self) -> dict[str, Any]:
            if engine is not None:
                payload = dict(engine.health_status())
                if service is not None:
                    payload["p1_3"] = service.health_status()
                return payload
            if service is not None:
                return service.health_status()
            return {"state": "ready"}

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/health", "/_internal/health", "/api/plugins/browser-host/health"):
                self._send_json(200, self._health_payload())
                return
            if self.path == "/api/plugins/browser-host/runtime-status":
                status = self._health_payload()
                code = 200 if status.get("state") != "degraded" else 503
                self._send_json(code, status)
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

        def do_POST(self) -> None:  # noqa: N802
            prefix = "/api/plugins/browser-host/sessions/"
            suffix = "/control"
            if service is None or not (self.path.startswith(prefix) and self.path.endswith(suffix)):
                self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})
                return
            session_id = unquote(self.path[len(prefix) : -len(suffix)]).strip("/")
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > 4096 or not session_id:
                self._send_json(400, {"error": {"code": "validation.invalid_input", "message": "Invalid control request"}})
                return
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw.decode("utf-8"))
                action = str(body.get("action", ""))
                note = body.get("note") if isinstance(body.get("note"), str) else None
                state = service.control(session_id, action=action, note=note)
                self._send_json(200, state)
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"error": {"code": "validation.invalid_input", "message": "Invalid JSON"}})
            except BrowserToolError as exc:
                self._send_json(400, exc.to_error_object())

    return _Handler


def main(argv: list[str] | None = None) -> int:
    """Run local loopback control server and manage pipe-controlled engine and P1-3 services."""
    parser = argparse.ArgumentParser(description="SoiaDeck browser-host subprocess runtime")
    parser.add_argument("--data-dir", required=True, help="Isolated plugin data directory")
    parser.add_argument("--port", type=int, default=0, help="Ephemeral loopback HTTP port")
    parser.add_argument("--browser-path", default="", help="Optional configured Chromium executable path")
    parser.add_argument("--proxy-mode", default="direct", choices=("direct", "system"))
    parser.add_argument("--notification-url", default="")
    args = parser.parse_args(argv)

    data_root = Path(args.data_dir)
    data_root.mkdir(parents=True, exist_ok=True)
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
    server = ThreadingHTTPServer(("127.0.0.1", int(args.port)), _make_handler(service, engine))
    port = int(server.server_address[1])
    print(json.dumps({"event": "ready", "port": port, "health": engine.health_status()}), flush=True)

    def _handle_signal(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        service.stop()
        engine.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
