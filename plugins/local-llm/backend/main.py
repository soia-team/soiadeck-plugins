"""Entry point of the local model plugin process."""

from __future__ import annotations

import json
import logging
import os
import signal
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "backend"

from . import runtime_context
from .api.http_server import PluginServer
from .composition import Services
from .host.model_launcher import rotate_and_prune_model_logs
from .lifecycle import watch_parent

_LOG = logging.getLogger("local_llm")
_ALLOWED_BIND_HOSTS = frozenset({"127.0.0.1", "::1"})


def _write_port_file(path: Path, port: int) -> None:
    fd, staged = tempfile.mkstemp(prefix=".port-", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"port": port}))
    os.replace(staged, path)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    host = os.environ.get("PLUGIN_BIND_HOST", "127.0.0.1")
    if host not in _ALLOWED_BIND_HOSTS:
        _LOG.error("refusing to bind outside loopback")
        return 2
    proxy_token = os.environ.pop("PLUGIN_PROXY_TOKEN", "")
    if not proxy_token:
        _LOG.error("no proxy token was given")
        return 2
    context = runtime_context.install(runtime_context.RuntimeContext(dict(os.environ)))
    if not context.available:
        _LOG.warning("no local models context was granted; model directories are unknown")
    rotate_and_prune_model_logs()
    services = Services(context)
    server = PluginServer((host, int(os.environ.get("PLUGIN_BIND_PORT", "0"))), services, proxy_token)
    port = int(server.server_address[1])
    port_file = os.environ.get("PLUGIN_PORT_FILE")
    if port_file:
        _write_port_file(Path(port_file), port)
    print(json.dumps({"event": "ready", "port": port}), flush=True)

    def stop(*_args: Any) -> None:
        threading.Thread(target=server.shutdown, name="local-llm-stop", daemon=True).start()

    def host_gone() -> None:
        services.lifecycle.handle("host_exit", services.lifecycle.epoch)
        stop()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    watch_parent(host_gone)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()
        services.lifecycle.handle("host_exit", services.lifecycle.epoch)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
