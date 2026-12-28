"""Loopback HTTP server entrypoint for the official soiadeck-notify-webhook-plugin plugin."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any
from urllib.parse import urlsplit

if __package__ in (None, "") and str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from config_store import PluginConfigStore
from delivery import WebhookDispatcher
from sanitizer import sanitize_outbound_payload

MAX_REQUEST_BODY_BYTES = 65536


def write_port_file_atomic(port_file_path: str, port: int) -> None:
    """Persist bound port atomically for PluginProcessSupervisor discovery."""
    if not port_file_path:
        return
    target = Path(port_file_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    tmp_path.write_text(f"{port}\n", encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, target)


def _read_manifest_version() -> str:
    env_ver = os.environ.get("PLUGIN_VERSION", "").strip()
    if env_ver:
        return env_ver
    manifest_path = Path(__file__).resolve().parent.parent / "soiadeck-plugin.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return str(manifest.get("version") or "0.1.0")
    except (OSError, ValueError):
        return "0.1.0"


class _WebhookPluginServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        config_store: PluginConfigStore,
        dispatcher: WebhookDispatcher,
        proxy_token: str,
        version: str,
    ) -> None:
        self.config_store = config_store
        self.dispatcher = dispatcher
        self.proxy_token = proxy_token
        self.version = version
        super().__init__(server_address, handler_cls)


class WebhookRequestHandler(BaseHTTPRequestHandler):
    """Authenticated local-only HTTP handler for health, config, status, and dispatch."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _authorized(self) -> bool:
        expected = getattr(self.server, "proxy_token", "")
        if not expected:
            return False
        provided = self.headers.get("X-SoiaDeck-Proxy-Token", "")
        return bool(provided) and hmac.compare_digest(provided, expected)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json_body(self) -> tuple[bool, dict[str, Any]]:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError:
            self._send_json(400, {"ok": False, "error": {"code": "request.invalid_body", "message": "Invalid Content-Length"}})
            return False, {}
        if length < 0 or length > MAX_REQUEST_BODY_BYTES:
            self._send_json(400, {"ok": False, "error": {"code": "request.invalid_body", "message": "Invalid payload size"}})
            return False, {}
        if length == 0:
            return True, {}
        raw = self.rfile.read(length)
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error": {"code": "request.invalid_body", "message": "Malformed JSON body"}})
            return False, {}
        if not isinstance(parsed, dict):
            self._send_json(400, {"ok": False, "error": {"code": "request.invalid_body", "message": "Body must be JSON object"}})
            return False, {}
        return True, parsed

    def do_GET(self) -> None:  # noqa: N802
        if not self._authorized():
            self._send_json(403, {"ok": False, "error": {"code": "auth.proxy_token_invalid", "message": "Forbidden"}})
            return
        path = urlsplit(self.path).path
        server: _WebhookPluginServer = self.server  # type: ignore[assignment]
        if path in ("/_internal/health", "/health"):
            self._send_json(
                200,
                {
                    "ok": True,
                    "status": "healthy",
                    "version": server.version,
                    "pid": os.getpid(),
                    "self_reported_counters": server.dispatcher.self_reported_counters(),
                },
            )
            return
        if path == "/api/plugins/soiadeck-notify-webhook-plugin/status":
            cfg = server.config_store.snapshot()
            self._send_json(
                200,
                {
                    "ok": True,
                    "version": server.version,
                    "config": cfg.public_summary(),
                    "delivery": server.dispatcher.snapshot_stats(),
                },
            )
            return
        self._send_json(404, {"ok": False, "error": {"code": "resource.not_found", "message": "Not found"}})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            self._send_json(403, {"ok": False, "error": {"code": "auth.proxy_token_invalid", "message": "Forbidden"}})
            return
        path = urlsplit(self.path).path
        server: _WebhookPluginServer = self.server  # type: ignore[assignment]
        ok, body = self._read_json_body()
        if not ok:
            return
        if path == "/_internal/config":
            cfg = server.config_store.reload()
            sys.stderr.write("[INFO] soiadeck-notify-webhook-plugin: config reloaded\n")
            sys.stderr.flush()
            self._send_json(200, {"ok": True, "config": cfg.public_summary()})
            return
        if path == "/_internal/notifications":
            event = sanitize_outbound_payload(body)
            if event is None:
                self._send_json(
                    400,
                    {"ok": False, "error": {"code": "request.invalid_body", "message": "Invalid notification event"}},
                )
                return
            accepted, reason = server.dispatcher.enqueue(event)
            self._send_json(
                202 if accepted else 200,
                {"ok": True, "accepted": accepted, "status": reason},
            )
            return
        self._send_json(404, {"ok": False, "error": {"code": "resource.not_found", "message": "Not found"}})


def main() -> int:
    """Start loopback soiadeck-notify-webhook-plugin HTTP server managed by PluginProcessSupervisor."""
    bind_host = os.environ.get("PLUGIN_BIND_HOST", "127.0.0.1").strip() or "127.0.0.1"
    raw_port = os.environ.get("PLUGIN_BIND_PORT", "0").strip() or "0"
    bind_port = int(raw_port)
    port_file = os.environ.get("PLUGIN_PORT_FILE", "").strip()
    proxy_token = os.environ.get("PLUGIN_PROXY_TOKEN", "").strip()

    config_store = PluginConfigStore()
    dispatcher = WebhookDispatcher(config_store)
    server = _WebhookPluginServer(
        (bind_host, bind_port),
        WebhookRequestHandler,
        config_store=config_store,
        dispatcher=dispatcher,
        proxy_token=proxy_token,
        version=_read_manifest_version(),
    )
    actual_port = int(server.server_address[1])
    write_port_file_atomic(port_file, actual_port)
    sys.stdout.write(json.dumps({"event": "ready", "port": actual_port}) + "\n")
    sys.stdout.flush()
    sys.stderr.write(f"[INFO] soiadeck-notify-webhook-plugin: server ready port={actual_port}\n")
    sys.stderr.flush()

    def _shutdown(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        dispatcher.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
