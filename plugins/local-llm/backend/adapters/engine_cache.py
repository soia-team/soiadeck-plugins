"""Bound the prefix cache omlx keeps on disk; left alone it takes up to half of the free space."""

from __future__ import annotations

import logging
import os
import shutil
from pathlib import Path

from ..domain.launch_command import CACHE_DIRECTORY, CACHE_LIMIT, NO_CACHE, cache_options
from ..messages import Message, fields

_LOG = logging.getLogger("local_llm.launch")
_GB = 1 << 30
LIMIT_GB = 40
NEEDED_GB = 150


def _size(folder: Path) -> int:
    """Bytes in regular files below this folder; links are neither followed nor counted."""
    total = 0
    for place, _folders, names in os.walk(folder, followlinks=False):
        for name in names:
            path = os.path.join(place, name)
            try:
                total += 0 if os.path.islink(path) else os.lstat(path).st_size
            except OSError:
                continue
    return total


def bounded(argv: list[str], settings: Path, config: str) -> tuple[list[str], dict | None]:
    """Return the arguments with a cache limit, or without a cache when the disk is too full.

    None stands for a command that already decides this itself. The directory is always named,
    because omlx remembers an earlier ``--no-cache`` in its settings until it is given one.
    """
    given = cache_options(argv)
    if given & {CACHE_LIMIT, NO_CACHE}:
        return argv, None
    limit = [CACHE_LIMIT, f"{LIMIT_GB}GB"]
    if CACHE_DIRECTORY in given:
        return [*argv, *limit], None
    folder = settings / "cache"
    # What this cache already holds counts as free, or it would switch itself off by growing.
    available = (shutil.disk_usage(settings).free + _size(folder)) // _GB
    if available < NEEDED_GB:
        _LOG.warning("disk cache off: config=%s available_gb=%d needed_gb=%d", config, available, NEEDED_GB)
        note = Message("cache.disk_low", available=available, needed=NEEDED_GB)
        return [*argv, NO_CACHE], {"enabled": False, "limit_gb": None, **fields("note", note)}
    return [*argv, CACHE_DIRECTORY, str(folder), *limit], {"enabled": True, "limit_gb": LIMIT_GB, **fields("note", None)}
