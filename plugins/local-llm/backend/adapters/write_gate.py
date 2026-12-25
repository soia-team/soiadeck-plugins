"""One switch for every write: closed on standby, and drained before the plugin lets go."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator


class NotActiveError(RuntimeError):
    """This process does not hold the plugin's write lock."""


class WriteGate:
    """Counts writes in progress so closing can wait for the last one."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._open = False
        self._writers = 0

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        with self._cond:
            self._open = True

    def close(self, *, timeout_s: float) -> bool:
        """Refuse new writes; return False when one is still running after the timeout."""
        with self._cond:
            self._open = False
            return self._cond.wait_for(lambda: self._writers == 0, timeout=timeout_s)

    @contextlib.contextmanager
    def writing(self) -> Iterator[None]:
        with self._cond:
            if not self._open:
                raise NotActiveError("plugin is not active")
            self._writers += 1
        try:
            yield
        finally:
            with self._cond:
                self._writers -= 1
                self._cond.notify_all()


GATE = WriteGate()
