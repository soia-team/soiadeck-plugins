"""Subprocess runtime entrypoint for plugins/local-network."""

from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
from typing import Any
from urllib.parse import parse_qs, urlsplit

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "backend"

from .service import NetworkRuntimeService

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

_ALLOWED_BIND_HOSTS = frozenset({"127.0.0.1", "::1"})
_MAX_REQUEST_BODY_BYTES = 65536
_HANDLER_TIMEOUT_S = 15
_PARENT_WATCH_INTERVAL_S = 0.5


class _LocalNetworkServer(ThreadingHTTPServer):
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

    thread = threading.Thread(target=_watch, name="local-network-parent-watch", daemon=True)
    thread.start()
    return thread


def _parse_bool(params: dict[str, list[str]], key: str) -> bool:
    raw = (params.get(key) or [""])[0].strip().lower()
    return raw in {"1", "true", "yes"}


def _parse_int(params: dict[str, list[str]], key: str, default: int) -> int:
    raw = (params.get(key) or [""])[0].strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _validate_bind_host(raw_host: str) -> str:
    host = raw_host.strip()
    if host not in _ALLOWED_BIND_HOSTS:
        raise ValueError(f"disallowed PLUGIN_BIND_HOST: {host!r}")
    return host


def _write_port_file_atomic(port_file: Path, port: int) -> None:
    target = port_file.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"port": int(port)}).encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".port-", dir=str(target.parent))
    try:
        os.chmod(tmp_name, 0o600)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
        os.chmod(target, 0o600)
    finally:
        if fd >= 0:
            os.close(fd)
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def _parse_content_length(headers: Any) -> tuple[int | None, tuple[int, str, str] | None]:
    if headers.get_all("Transfer-Encoding"):
        return None, (400, "request.invalid_body", "Transfer-Encoding is not supported")
    raw_values = headers.get_all("Content-Length")
    if not raw_values:
        return 0, None
    if len(raw_values) != 1:
        return None, (400, "request.invalid_body", "Duplicate Content-Length header")
    raw = str(raw_values[0]).strip()
    if not raw or not raw.isascii() or not raw.isdigit():
        try:
            parsed = int(raw)
        except ValueError:
            return None, (400, "request.invalid_body", "Invalid Content-Length header")
        if parsed < 0:
            return None, (400, "request.invalid_body", "Negative Content-Length header")
        return None, (400, "request.invalid_body", "Invalid Content-Length header")
    length = int(raw)
    if length < 0:
        return None, (400, "request.invalid_body", "Negative Content-Length header")
    if length > _MAX_REQUEST_BODY_BYTES:
        return None, (413, "request.payload_too_large", "Request body exceeds limit")
    return length, None


def _make_handler(service: NetworkRuntimeService, proxy_token: str) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        timeout = _HANDLER_TIMEOUT_S

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _authorized_proxy(self) -> bool:
            if not proxy_token:
                return False
            values = self.headers.get_all("X-SoiaDeck-Proxy-Token")
            if not values or len(values) != 1:
                return False
            presented = values[0]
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
                self._send_json(
                    403,
                    {"error": {"code": "auth.authentication_required", "message": "Forbidden"}},
                )
                return
            parsed = urlsplit(self.path)
            path = parsed.path
            params = parse_qs(parsed.query)
            if path in ("/health", "/_internal/health", "/api/plugins/local-network/health"):
                self._send_json(200, service.internal_health())
                return
            if path == "/api/plugins/local-network/network":
                self._send_json(200, service.network(refresh=_parse_bool(params, "refresh")))
                return
            if path == "/api/plugins/local-network/network/probe":
                self._send_json(200, service.probe())
                return
            if path == "/api/plugins/local-network/network/apps":
                self._send_json(200, service.apps(refresh=_parse_bool(params, "refresh")))
                return
            if path == "/api/plugins/local-network/network/apps/history":
                self._send_json(200, service.apps_history(days=_parse_int(params, "days", 7)))
                return
            if path == "/api/plugins/local-network/history/network":
                self._send_json(200, service.history_network(hours=_parse_int(params, "hours", 24)))
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorized_proxy():
                self._send_json(
                    403,
                    {"error": {"code": "auth.authentication_required", "message": "Forbidden"}},
                )
                return
            length, err = _parse_content_length(self.headers)
            if err is not None:
                status, code, message = err
                self._send_json(status, {"error": {"code": code, "message": message}})
                return
            if length and length > 0:
                self.rfile.read(length)
            path = urlsplit(self.path).path
            if path == "/_internal/config":
                summary = service.reload_config()
                self._send_json(200, {"ok": True, **summary})
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

    return _Handler


def main() -> int:
    """Start the isolated local-network HTTP server and publish its bound port."""
    host = _validate_bind_host(os.environ.get("PLUGIN_BIND_HOST", "127.0.0.1"))
    port = int(os.environ.get("PLUGIN_BIND_PORT", "0"))
    data_dir = Path(os.environ.get("PLUGIN_DATA_DIR", ".")).resolve()
    config_dir = Path(os.environ.get("PLUGIN_CONFIG_DIR", str(data_dir))).resolve()
    proxy_token = os.environ.pop("PLUGIN_PROXY_TOKEN", "")
    plugin_version = os.environ.get("PLUGIN_VERSION", "0.1.0")

    service = NetworkRuntimeService(
        data_dir=data_dir,
        config_dir=config_dir,
        plugin_version=plugin_version,
    )
    server = _LocalNetworkServer((host, port), _make_handler(service, proxy_token))
    actual_port = int(server.server_address[1])
    port_file = os.environ.get("PLUGIN_PORT_FILE", "").strip()
    if port_file:
        _write_port_file_atomic(Path(port_file), actual_port)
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
    service.start_sampling()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        stop_event.set()
        service.close()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
