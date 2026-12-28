"""Subprocess runtime entrypoint for plugins/soiadeck-ops-otlp-plugin."""

from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "backend"

from .exporter_worker import ExporterWorker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def _make_handler(worker: ExporterWorker, proxy_token: str) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _authorized_proxy(self) -> bool:
            if not proxy_token:
                return False
            presented = self.headers.get("X-SoiaDeck-Proxy-Token")
            if not isinstance(presented, str) or not presented:
                return False
            return hmac.compare_digest(presented.encode("utf-8"), proxy_token.encode("utf-8"))

        def _send_json(self, status: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if not self._authorized_proxy():
                self._send_json(403, {"error": {"code": "auth.authentication_required", "message": "Forbidden"}})
                return
            path = self.path.split("?", 1)[0]
            if path in ("/health", "/_internal/health", "/api/plugins/soiadeck-ops-otlp-plugin/health"):
                self._send_json(200, worker.internal_health())
                return
            if path == "/api/plugins/soiadeck-ops-otlp-plugin/status":
                self._send_json(200, {"ok": True, **worker.status_snapshot()})
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorized_proxy():
                self._send_json(403, {"error": {"code": "auth.authentication_required", "message": "Forbidden"}})
                return
            length = int(self.headers.get("Content-Length") or "0")
            if length > 0:
                self.rfile.read(min(length, 65536))
            path = self.path.split("?", 1)[0]
            if path == "/_internal/config":
                snapshot = worker.reload_config()
                self._send_json(200, {"ok": True, "enabled": snapshot["enabled"]})
                return
            if path == "/api/plugins/soiadeck-ops-otlp-plugin/flush":
                result = worker.export_once()
                self._send_json(200, result)
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

    return _Handler


def main() -> int:
    """Start isolated OTLP exporter HTTP runtime and background polling loop."""
    host = os.environ.get("PLUGIN_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("PLUGIN_BIND_PORT", "0"))
    data_dir = Path(os.environ.get("PLUGIN_DATA_DIR", ".")).resolve()
    proxy_token = os.environ.get("PLUGIN_PROXY_TOKEN", "")
    plugin_version = os.environ.get("PLUGIN_VERSION", "0.1.0")

    worker = ExporterWorker(data_dir=data_dir, plugin_version=plugin_version)
    worker.start()

    server = ThreadingHTTPServer((host, port), _make_handler(worker, proxy_token))
    actual_port = int(server.server_address[1])
    port_file = os.environ.get("PLUGIN_PORT_FILE", "").strip()
    if port_file:
        Path(port_file).write_text(json.dumps({"port": actual_port}), encoding="utf-8")
    print(json.dumps({"event": "ready", "port": actual_port}), flush=True)

    def _handle_signal(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    try:
        server.serve_forever()
    finally:
        worker.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
