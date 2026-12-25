"""Start the gateway on a socket this process has bound, and give it orders over a pipe."""

from __future__ import annotations

import errno
import json
import logging
import secrets
import socket
import subprocess
import sys
import threading
from pathlib import Path

from ..adapters.process_ledger import (
    ROLE_GATEWAY,
    LedgerDamagedError,
    OwnedProcess,
    ProcessLedger,
)
from ..adapters.write_gate import NotActiveError
from ..runtime_context import current
from .process_control import end_child

_LOG = logging.getLogger("local_llm.gateway.process")
_MAIN = Path(__file__).resolve().parent.parent / "gateway" / "main.py"


class PortTakenError(RuntimeError):
    """Another program holds the port."""


def bind(port: int) -> socket.socket:
    """Listen on the loopback port, or say that it is taken."""
    # A listener on all addresses would not make bind fail, but it owns the port all the same.
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            raise PortTakenError(port)
    listener = socket.socket()
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(128)
    except OSError as exc:
        listener.close()
        if exc.errno in (errno.EADDRINUSE, errno.EACCES):
            raise PortTakenError(port) from exc
        raise
    return listener


class GatewayProcess:
    """One running gateway; it reports how many answers it is still writing."""

    def __init__(self, ledger: ProcessLedger, listener: socket.socket, access: dict):
        self.port = int(listener.getsockname()[1])
        self.streams = 0
        self.ready, self.released, self.ended = threading.Event(), threading.Event(), threading.Event()
        self._ledger = ledger
        self._orders = threading.Lock()
        fd = listener.fileno()
        argv = [sys.executable, str(_MAIN), "--port", str(self.port), "--listen-fd", str(fd)]
        # Several may be recorded at once: an earlier one can still be finishing its answers.
        record = ledger.begin(f"gateway-{secrets.token_hex(4)}", ROLE_GATEWAY, self.port, argv)
        try:
            self._process = subprocess.Popen(
                argv,
                env=current().gateway_env(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                pass_fds=(fd,),
                start_new_session=True,
                text=True,
            )
        except OSError:
            ledger.discard(record)
            raise
        self.record: OwnedProcess = record
        try:
            self.record = ledger.complete(record, self._process.pid)
            self._order(access)
        except BaseException:
            end_child(self._process)
            raise
        threading.Thread(target=self._listen, name=f"local-llm-gateway-{self.pid}", daemon=True).start()

    @property
    def pid(self) -> int:
        return self._process.pid

    @property
    def alive(self) -> bool:
        return self._process.poll() is None

    def _order(self, document: dict) -> None:
        with self._orders:
            try:
                assert self._process.stdin is not None
                self._process.stdin.write(json.dumps(document) + "\n")
                self._process.stdin.flush()
            except (OSError, ValueError):
                _LOG.info("gateway no longer takes orders: pid=%d", self.pid)

    def _listen(self) -> None:
        assert self._process.stdout is not None
        for line in self._process.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if type(event.get("streams")) is int:
                self.streams = event["streams"]
            if event.get("ready"):
                self.ready.set()
            if event.get("released"):
                self.released.set()
        code = self._process.wait()
        self.streams = 0
        _LOG.info("gateway ended: pid=%d code=%d", self.pid, code)
        self.ended.set()
        try:
            self._ledger.discard(self.record)
        except (NotActiveError, LedgerDamagedError, OSError):
            # The next process to become active drops records of processes that are gone.
            pass

    def push_context(self, document: dict) -> None:
        self._order({"do": "context", "document": document})

    def release(self, *, wait_s: float) -> bool:
        """Close the port and let running answers finish; False if it did not confirm in time."""
        self._order({"do": "release"})
        return self.released.wait(wait_s) or self.ended.is_set()

    def end(self) -> bool:
        end_child(self._process)
        return self.ended.wait(2.0) or not self.alive
