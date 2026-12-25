"""One lock file between the plugin and its gateway: models change under it, requests leave under it."""

from __future__ import annotations

import contextlib
import fcntl
import threading
import time
from collections.abc import Iterator
from pathlib import Path

FILE_NAME = "model-runtime.lock"
_POLL_S = 0.02


class RuntimeLockTimeout(RuntimeError):
    """The other side did not finish in time."""


class RuntimeLock:
    def __init__(self, data_dir: Path):
        self._path = data_dir / FILE_NAME

    @property
    def data_dir(self) -> Path:
        return self._path.parent

    @contextlib.contextmanager
    def _held(self, mode: int, timeout_s: float) -> Iterator[None]:
        deadline = time.monotonic() + timeout_s
        with open(self._path, "a", encoding="utf-8") as handle:
            while True:
                try:
                    fcntl.flock(handle, mode | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise RuntimeLockTimeout(FILE_NAME) from None
                    time.sleep(_POLL_S)
            yield

    def sending(self, *, timeout_s: float = 10.0):
        """Held while a request is checked and handed to a model; several may hold it at once."""
        return self._held(fcntl.LOCK_SH, timeout_s)

    def changing(self) -> ModelChange:
        return ModelChange(self)

    def _exclusive(self, timeout_s: float):
        return self._held(fcntl.LOCK_EX, timeout_s)


class ModelChange:
    """Held while a model's process is replaced; one thread may enter it repeatedly."""

    _TIMEOUT_S = 30.0

    def __init__(self, lock: RuntimeLock):
        self._lock = lock
        self._thread = threading.RLock()
        self._depth = 0
        self._file: contextlib.AbstractContextManager[None] | None = None

    def __enter__(self) -> None:
        self._thread.acquire()
        try:
            if self._depth == 0:
                held = self._lock._exclusive(self._TIMEOUT_S)
                held.__enter__()
                self._file = held
            self._depth += 1
        except BaseException:
            self._thread.release()
            raise

    def __exit__(self, *error: object) -> None:
        try:
            self._depth -= 1
            if self._depth == 0 and self._file is not None:
                held, self._file = self._file, None
                held.__exit__(None, None, None)
        finally:
            self._thread.release()
