"""Deterministic SHA-256 content digest over model code and config files."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from ..domain.trust_remote_code import CODE_DIGEST_PREFIX
from ..ports.model_code_digest import ModelCodeDigestError
from ..runtime_context import expand_user
from .declared_code import declared_code_file

_CODE_FILE_SUFFIXES = (".py", ".pyw", ".json", ".jinja")
_READ_CHUNK_SIZE = 65536


def _validate_entry_name(name: str) -> None:
    if not name or name in (".", "..") or "/" in name or "\\" in name or "\x00" in name:
        raise ModelCodeDigestError("unsafe_entry_name")


def _is_digested_file(name: str) -> bool:
    return name.lower().endswith(_CODE_FILE_SUFFIXES)


def _hash_regular_file(path: str) -> tuple[int, str]:
    hasher = hashlib.sha256()
    size = 0
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as fh:
            while True:
                chunk = fh.read(_READ_CHUNK_SIZE)
                if not chunk:
                    break
                size += len(chunk)
                hasher.update(chunk)
    except OSError as exc:
        raise ModelCodeDigestError(
            f"unreadable_model_file:{type(exc).__name__}"
        ) from exc
    return size, hasher.hexdigest()


def _collect_digested_files(root: Path) -> list[tuple[str, str]]:
    collected: list[tuple[str, str]] = []
    stack: list[tuple[Path, str]] = [(root, "")]
    while stack:
        current_dir, rel_prefix = stack.pop()
        try:
            with os.scandir(current_dir) as it:
                entries = list(it)
        except OSError as exc:
            raise ModelCodeDigestError(
                f"unreadable_model_dir:{type(exc).__name__}"
            ) from exc
        for entry in entries:
            _validate_entry_name(entry.name)
            try:
                if entry.is_symlink():
                    raise ModelCodeDigestError("symlink_not_allowed")
                resolved = Path(os.path.realpath(entry.path))
            except OSError as exc:
                raise ModelCodeDigestError(f"stat_failed:{type(exc).__name__}") from exc
            if not resolved.is_relative_to(root):
                raise ModelCodeDigestError("path_escape")
            rel_posix = f"{rel_prefix}/{entry.name}" if rel_prefix else entry.name
            if entry.is_dir(follow_symlinks=False):
                stack.append((Path(entry.path), rel_posix))
            elif entry.is_file(follow_symlinks=False) and _is_digested_file(entry.name):
                collected.append((rel_posix, str(resolved)))
    collected.sort(key=lambda item: item[0])
    return collected


def compute_model_code_digest(model_path: str) -> str:
    """Compute a deterministic SHA-256 manifest digest over model scripts and configs."""
    if (
        not isinstance(model_path, str)
        or not model_path.strip()
        or "\x00" in model_path
    ):
        raise ModelCodeDigestError("invalid_model_path")
    expanded = expand_user(model_path)
    raw = expanded.rstrip(os.sep) or expanded
    try:
        if os.path.islink(raw):
            raise ModelCodeDigestError("symlink_not_allowed")
        root = Path(os.path.realpath(raw))
    except OSError as exc:
        raise ModelCodeDigestError(f"invalid_model_root:{type(exc).__name__}") from exc
    if not root.exists() or not root.is_dir():
        raise ModelCodeDigestError("missing_model_dir")

    files = _collect_digested_files(root)
    declared = declared_code_file(str(root)) if os.path.lexists(root / "config.json") else None
    if declared is not None and declared not in {rel for rel, _path in files}:
        raise ModelCodeDigestError("model_file_not_covered")
    manifest = hashlib.sha256()
    for rel_posix, full_path in files:
        size, file_hex = _hash_regular_file(full_path)
        line = f"{rel_posix}\x00{size}\x00{file_hex}\n".encode()
        manifest.update(line)
    return f"{CODE_DIGEST_PREFIX}{manifest.hexdigest()}"


class FilesystemModelCodeDigestAdapter:
    """Filesystem implementation of ModelCodeDigestPort."""

    def compute(self, model_path: str) -> str:
        """Compute canonical directory content digest; raises ModelCodeDigestError."""
        return compute_model_code_digest(model_path)
