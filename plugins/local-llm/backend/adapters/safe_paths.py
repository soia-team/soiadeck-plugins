"""Create and delete below a model directory without ever leaving it through a link."""

from __future__ import annotations

import os
import shutil
import stat


class UnsafePathError(OSError):
    """The path is not strictly inside the directory, or a link stands in the way."""


def checked_path(root: str, *parts: str) -> str:
    """Join *parts* below *root* and refuse links, special files and anything outside.

    Components that do not exist yet are fine; *root* itself is never returned.
    """
    base = os.path.realpath(root)
    names = [name for part in parts for name in part.split("/")]
    if not names or any(name in ("", ".", "..") or "\\" in name or "\0" in name for name in names):
        raise UnsafePathError("unsafe path component")
    path = base
    for index, name in enumerate(names):
        path = os.path.join(path, name)
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            continue
        last = index == len(names) - 1
        if not stat.S_ISDIR(mode) and not (last and stat.S_ISREG(mode)):
            raise UnsafePathError("a link or special file is in the way")
    if os.path.commonpath((base, path)) != base or path == base:
        raise UnsafePathError("outside the model directory")
    return path


def make_directories(root: str, *parts: str) -> str:
    """Create a directory below *root* one level at a time, checking every level."""
    names = [name for part in parts for name in part.split("/")]
    for depth in range(1, len(names) + 1):
        path = checked_path(root, *names[:depth])
        try:
            os.mkdir(path)
        except FileExistsError:
            if not stat.S_ISDIR(os.lstat(path).st_mode):
                raise UnsafePathError("a link or special file is in the way") from None
    return checked_path(root, *names)


def remove_file(root: str, *parts: str) -> None:
    path = checked_path(root, *parts)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def remove_directory(root: str, *parts: str) -> None:
    """Delete one directory below *root*; links inside it are removed, not followed."""
    path = checked_path(root, *parts)
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise UnsafePathError("not a directory")
    if not shutil.rmtree.avoids_symlink_attacks:
        raise UnsafePathError("this system cannot delete a directory safely")
    shutil.rmtree(path)
