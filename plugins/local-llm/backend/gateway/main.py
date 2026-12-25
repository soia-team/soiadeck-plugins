"""Entry point of the gateway process; the plugin starts it and it never outlives the plugin."""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import socket
import sys
import threading
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
    __package__ = "backend.gateway"

from .. import runtime_context
from ..adapters.gateway_credential import GatewayCredential
from ..adapters.persistence.llm_store import DATABASE_NAME, install_store
from ..adapters.platform_control import PlatformControl
from ..adapters.serve_trust_guard import ServeTrustGuardAdapter
from ..host.model_upstream import ModelUpstream
from ..host.runtime_lock import RuntimeLock
from ..host.serve_config import ServeConfigAdapter
from .admission import Admission
from .server import DRAIN_TIMEOUT_S, GatewayServer

_LOG = logging.getLogger("local_llm.gateway")
LOG_NAME = "gateway.log"
_LOG_BYTES, _LOG_FILES = 2 << 20, 3
_say = threading.Lock()


def _report(**event: object) -> None:
    """One line per change, for the plugin on the other end of the pipe."""
    with _say:
        try:
            sys.stdout.write(json.dumps(event) + "\n")
            sys.stdout.flush()
        except (OSError, ValueError):
            pass


def _obey(server: GatewayServer, context: runtime_context.RuntimeContext) -> None:
    """Follow the plugin's instructions; when the pipe closes the plugin is gone and so are we."""
    for line in sys.stdin:
        try:
            order = json.loads(line)
        except ValueError:
            continue
        if order.get("do") == "release":
            server.release()
        elif order.get("do") == "context":
            context.update(order.get("document"))
    _LOG.info("the plugin is gone, exiting")
    os._exit(0)


def main() -> int:
    options = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    context = runtime_context.install(runtime_context.RuntimeContext(dict(os.environ)))
    context.logs_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        context.logs_dir / LOG_NAME, maxBytes=_LOG_BYTES, backupCount=_LOG_FILES, encoding="utf-8"
    )
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s", handlers=[handler]
    )
    # Permissions to run a model's own code are only read here.
    install_store(context.data_dir / DATABASE_NAME).open_for_read()
    access = json.loads(sys.stdin.readline())
    admission = Admission(PlatformControl(access.get("url"), access.get("token")))
    server = GatewayServer(
        socket.socket(fileno=int(options["--listen-fd"])),
        credential=GatewayCredential(context.data_dir),
        upstream=ModelUpstream(ServeConfigAdapter(), RuntimeLock(context.data_dir), ServeTrustGuardAdapter()),
        admission=admission,
        on_streams=lambda count: _report(streams=count),
    )
    admission.start()
    threading.Thread(target=_obey, args=(server, context), name="local-llm-gateway-orders", daemon=True).start()
    _LOG.info("listening: port=%d pid=%d", server.port, os.getpid())
    _report(ready=True)
    server.serve_forever(poll_interval=0.1)
    server.socket.close()
    _report(released=True)
    if not server.wait_idle(timeout_s=DRAIN_TIMEOUT_S):
        _LOG.warning(
            "drain timeout reached, forcing gateway exit: port=%d active=%d timeout_s=%.1f",
            server.port,
            server.active_count,
            DRAIN_TIMEOUT_S,
        )
        logging.shutdown()
        os._exit(0)
    _LOG.info("released and finished: port=%d", server.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
