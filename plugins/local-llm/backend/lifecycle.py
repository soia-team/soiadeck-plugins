"""Standby, active and released: which process may write, and how it changes hands."""

from __future__ import annotations

import fcntl
import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO

from .adapters.write_gate import WriteGate

_LOG = logging.getLogger("local_llm.lifecycle")

LIFECYCLE_VERSION = 1
STANDBY = "standby"
ACTIVE = "active"
RELEASED = "released"
_ANSWER_WITHIN_S = 2.0
_WRITE_DRAIN_S = 2.0
_PARENT_POLL_S = 2.0


class Lifecycle:
    """Holds the write lock while active; the lock file is freed by the system if we die."""

    def __init__(
        self,
        lock_path: Path,
        gate: WriteGate,
        *,
        prepare: Callable[[], None],
        on_active: Callable[[], None],
        on_release: Callable[[], None],
    ):
        self._lock_path = lock_path
        self._gate = gate
        self._prepare = prepare
        self._on_active = on_active
        self._on_release = on_release
        self._state = threading.Lock()
        self._handle: IO[str] | None = None
        self._worker: threading.Thread | None = None
        self.role = STANDBY
        self.epoch = 0

    def report(self) -> dict:
        return {"lifecycle": LIFECYCLE_VERSION, "lifecycle_role": self.role, "lifecycle_epoch": self.epoch}

    def handle(self, phase: object, epoch: object) -> tuple[int, dict]:
        """Answer one host call; repeating a call with the same number changes nothing."""
        if type(epoch) is not int or epoch < 0 or phase not in ("take_over", "resume", "release", "host_exit"):
            return 400, {"retryable": False}
        if epoch < self.epoch and phase != "host_exit":
            return 409, {"retryable": False}
        if phase in ("release", "host_exit"):
            return self._release(epoch)
        return self._take_over(epoch)

    def _take_over(self, epoch: int) -> tuple[int, dict]:
        with self._state:
            if self.role == ACTIVE:
                self.epoch = epoch
                return self._acknowledge()
            self.epoch = epoch
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._activate, name="local-llm-take-over", daemon=True)
                self._worker.start()
            worker = self._worker
        worker.join(_ANSWER_WITHIN_S)
        with self._state:
            if self.role == ACTIVE:
                return self._acknowledge()
        return 503, {"retryable": True}

    def _activate(self) -> None:
        started = time.monotonic()
        handle = self._lock()
        if handle is None:
            _LOG.info("write lock is held by another process")
            return
        self._gate.open()
        try:
            self._prepare()
        except Exception as exc:  # noqa: BLE001 the plugin still serves and reports the storage error
            _LOG.exception("preparation failed: %s", type(exc).__name__)
        with self._state:
            self._handle = handle
            self.role = ACTIVE
        threading.Thread(target=self._on_active, name="local-llm-resume", daemon=True).start()
        _LOG.info("active: epoch=%d duration_ms=%d", self.epoch, int((time.monotonic() - started) * 1000))

    def _lock(self) -> IO[str] | None:
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self._lock_path, "a", encoding="utf-8")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return None
        return handle

    def _release(self, epoch: int) -> tuple[int, dict]:
        worker = self._worker
        if worker is not None:
            worker.join(_ANSWER_WITHIN_S)
        with self._state:
            if self._worker is not None and self._worker.is_alive():
                return 503, {"retryable": True}
            self._on_release()
            if not self._gate.close(timeout_s=_WRITE_DRAIN_S):
                _LOG.warning("a write is still running, not released: epoch=%d", epoch)
                self._gate.open()
                return 503, {"retryable": True}
            if self._handle is not None:
                self._handle.close()
                self._handle = None
            self.role = RELEASED
            self.epoch = max(self.epoch, epoch)
            return self._acknowledge()

    def _acknowledge(self) -> tuple[int, dict]:
        return 200, {"role": self.role, "epoch": self.epoch}


def watch_parent(on_gone: Callable[[], None], *, interval_s: float = _PARENT_POLL_S) -> threading.Thread:
    """Call *on_gone* once the process that started us has exited without telling us."""
    parent = os.getppid()

    def watch() -> None:
        while os.getppid() == parent:
            time.sleep(interval_s)
        _LOG.warning("host process is gone, exiting")
        on_gone()

    thread = threading.Thread(target=watch, name="local-llm-parent-watch", daemon=True)
    thread.start()
    return thread
