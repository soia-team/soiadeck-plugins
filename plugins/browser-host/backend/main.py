"""Subprocess runtime entrypoint for the official browser-host plugin."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import signal
import sys
import threading
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "backend"

from .browser_engine import BrowserEngine
from .errors import BrowserEngineError


def _make_handler(engine: BrowserEngine) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/health", "/_internal/health", "/api/plugins/browser-host/health"):
                self._send_json(200, engine.health_status())
                return
            if self.path == "/api/plugins/browser-host/runtime-status":
                status = engine.health_status()
                code = 200 if status.get("state") != "degraded" else 503
                self._send_json(code, status)
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

    return _Handler


def main(argv: list[str] | None = None) -> int:
    """Run local loopback control server and manage the pipe-controlled engine lifecycle."""
    parser = argparse.ArgumentParser(description="SoiaDeck browser-host subprocess runtime")
    parser.add_argument("--data-dir", required=True, help="Isolated plugin data directory")
    parser.add_argument("--port", type=int, default=0, help="Ephemeral loopback HTTP port")
    parser.add_argument("--browser-path", default="", help="Optional configured Chromium executable path")
    parser.add_argument("--proxy-mode", default="direct", choices=("direct", "system"))
    args = parser.parse_args(argv)

    engine = BrowserEngine(
        data_root=Path(args.data_dir),
        configured_executable=args.browser_path or None,
        proxy_mode=args.proxy_mode,
    )
    try:
        engine.start()
    except BrowserEngineError:
        pass

    server = ThreadingHTTPServer(("127.0.0.1", int(args.port)), _make_handler(engine))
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
        engine.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
