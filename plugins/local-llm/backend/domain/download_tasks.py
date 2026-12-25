"""Shared active download-task reader bridge between market install and model list."""

from __future__ import annotations

import threading
from collections.abc import Callable

_LOCK = threading.Lock()
_READER: Callable[[], object] | None = None


def bind_download_tasks(reader: Callable[[], object]) -> None:
    """Register the process-local active download task reader."""
    with _LOCK:
        global _READER
        _READER = reader


def read_download_tasks():
    """Return active market tasks from the registered reader, or an empty list."""
    with _LOCK:
        reader = _READER
    return reader() if reader is not None else []
