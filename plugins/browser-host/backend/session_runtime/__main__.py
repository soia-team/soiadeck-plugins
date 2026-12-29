"""Standalone subprocess entrypoint for browser-host session HTTP/SSE service."""

from __future__ import annotations

import argparse
import os
import signal
import sys
from pathlib import Path

if __package__ in (None, ""):
    _BACKEND_DIR = Path(__file__).resolve().parent.parent
    if str(_BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(_BACKEND_DIR))
    __package__ = "session_runtime"

from .http_server import BrowserHostP14Runtime, NullCdpTransport, start_session_http_server
from .screencast_stream import DEFAULT_KEEPALIVE_S


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Browser Host Session HTTP/SSE Service")
    parser.parse_args(argv)

    host = os.environ.get("PLUGIN_BIND_HOST", "127.0.0.1")
    port = int(os.environ.get("PLUGIN_BIND_PORT", "0"))
    data_dir = Path(os.environ.get("PLUGIN_DATA_DIR", ".")).resolve()
    port_file_env = os.environ.get("PLUGIN_PORT_FILE", "").strip()
    port_file = Path(port_file_env) if port_file_env else None
    proxy_token = os.environ.get("PLUGIN_PROXY_TOKEN", "")
    keepalive_ms = float(os.environ.get("BROWSER_HOST_KEEPALIVE_MS", str(int(DEFAULT_KEEPALIVE_S * 1000))))

    runtime = BrowserHostP14Runtime(
        NullCdpTransport(),
        data_dir=data_dir,
        proxy_token=proxy_token,
        keepalive_s=max(0.05, keepalive_ms / 1000.0),
    )
    server, _thread = start_session_http_server(runtime, host=host, port=port, port_file=port_file)

    def _stop(_signum, _frame) -> None:
        runtime.shutdown_event.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        while not runtime.shutdown_event.is_set():
            runtime.shutdown_event.wait(timeout=0.5)
    finally:
        server.shutdown()
        server.server_close()
        runtime.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
