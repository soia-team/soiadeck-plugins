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

_HANDLER_TIMEOUT_S = 15
_PARENT_WATCH_INTERVAL_S = 0.5


class _OtlpPluginServer(ThreadingHTTPServer):
    daemon_threads = True


def _parse_positive_pid(raw: str | None) -> int | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned.isdigit():
        return None
    val = int(cleaned)
    return val if val > 1 else None


def _pid_is_dead(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (PermissionError, OSError):
        return False
    return False


def _start_parent_watcher(
    stop_event: threading.Event,
    on_parent_gone: Any,
    *,
    expected_parent_pid: int | None = None,
) -> threading.Thread:
    initial_ppid = os.getppid()
    watch_pid = expected_parent_pid if expected_parent_pid is not None else initial_ppid

    def _watch() -> None:
        while not stop_event.is_set():
            current_ppid = os.getppid()
            if (
                initial_ppid <= 1
                or current_ppid != initial_ppid
                or (watch_pid > 1 and _pid_is_dead(watch_pid))
            ):
                on_parent_gone()
                return
            stop_event.wait(_PARENT_WATCH_INTERVAL_S)

    thread = threading.Thread(target=_watch, name="ops-otlp-parent-watch", daemon=True)
    thread.start()
    return thread


def _make_handler(worker: ExporterWorker, proxy_token: str) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        timeout = _HANDLER_TIMEOUT_S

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

    server = _OtlpPluginServer((host, port), _make_handler(worker, proxy_token))
    actual_port = int(server.server_address[1])
    port_file = os.environ.get("PLUGIN_PORT_FILE", "").strip()
    if port_file:
        Path(port_file).write_text(json.dumps({"port": actual_port}), encoding="utf-8")
    print(json.dumps({"event": "ready", "port": actual_port}), flush=True)

    stop_event = threading.Event()
    shutdown_lock = threading.Lock()
    shutdown_started = False

    def _request_shutdown() -> None:
        nonlocal shutdown_started
        with shutdown_lock:
            if shutdown_started:
                return
            shutdown_started = True
        stop_event.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    def _handle_signal(_signum: int, _frame: Any) -> None:
        _request_shutdown()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    _start_parent_watcher(
        stop_event,
        _request_shutdown,
        expected_parent_pid=_parse_positive_pid(os.environ.get("PLUGIN_PARENT_PID")),
    )
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        stop_event.set()
        worker.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
