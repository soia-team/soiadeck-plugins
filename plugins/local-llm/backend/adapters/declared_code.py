"""What a model says about running a Python file of its own.

``model_file`` in config.json makes MLX servers import that file. Several releases do so
without any flag, so the declaration alone decides, never the launch command.
"""

from __future__ import annotations

import json
import os
import stat

from ..ports.model_code_digest import ModelCodeDigestError

_MAX_CONFIG_BYTES = 16 << 20
_SUFFIXES = (".py", ".pyw")


class ConfigUnreadableError(ModelCodeDigestError):
    """It is unknown whether the model runs code of its own."""


class CodeFileNotAllowedError(ModelCodeDigestError):
    """The declared file cannot be covered by the content digest."""


def declared_code_file(model_dir: str) -> str | None:
    """Return the declared file relative to the model, or None when there is none."""
    try:
        with open(os.path.join(model_dir, "config.json"), "rb") as handle:
            raw = handle.read(_MAX_CONFIG_BYTES + 1)
        config = json.loads(raw) if len(raw) <= _MAX_CONFIG_BYTES else None
    except (OSError, ValueError, RecursionError) as exc:
        raise ConfigUnreadableError(f"config_unreadable:{type(exc).__name__}") from exc
    if not isinstance(config, dict):
        raise ConfigUnreadableError("config_unreadable")
    name = config.get("model_file")
    if name is None:
        return None
    if not isinstance(name, str) or not name.endswith(_SUFFIXES) or "\\" in name or "\0" in name:
        raise CodeFileNotAllowedError("model_file_not_allowed")
    path = os.path.realpath(model_dir)
    parts = name.split("/")
    for index, part in enumerate(parts):
        if part in ("", ".", ".."):
            raise CodeFileNotAllowedError("model_file_not_allowed")
        path = os.path.join(path, part)
        try:
            mode = os.lstat(path).st_mode
        except OSError as exc:
            raise CodeFileNotAllowedError("model_file_missing") from exc
        if not (stat.S_ISREG(mode) if index == len(parts) - 1 else stat.S_ISDIR(mode)):
            raise CodeFileNotAllowedError("model_file_not_allowed")
    return name


def models_below(directory: str) -> list[str]:
    """Every folder with a config.json that a server given this directory could load.

    Such a server looks one or two levels down, passing over names that begin with a dot. In
    a hub cache entry it takes the snapshot the reference names, or any other. A directory
    that is a model itself counts as well.
    """
    found = [directory] if _has_config(directory) else []
    for child in _folders(directory):
        if _has_config(child):
            found.append(child)
            continue
        if os.path.basename(child).startswith("models--"):
            found += [item for item in _snapshots(child) if _has_config(item)]
        for grandchild in _folders(child):
            if _has_config(grandchild):
                found.append(grandchild)
    return found


def _snapshots(entry: str) -> list[str]:
    root = os.path.join(entry, "snapshots")
    if not os.path.isdir(root):
        return []
    named = []
    for reference in ("main", "master"):
        try:
            with open(os.path.join(entry, "refs", reference), encoding="utf-8") as handle:
                named.append(os.path.realpath(os.path.join(root, handle.read(4096).strip())))
        except (OSError, ValueError):
            continue
    return [*_folders(root, hidden=True), *(item for item in named if os.path.isdir(item))]


def _folders(directory: str, *, hidden: bool = False) -> list[str]:
    try:
        names = sorted(os.listdir(directory))
    except OSError as exc:
        raise ConfigUnreadableError(f"directory_unreadable:{type(exc).__name__}") from exc
    paths = [os.path.join(directory, name) for name in names if hidden or not name.startswith(".")]
    return [path for path in paths if os.path.isdir(path)]


def _has_config(directory: str) -> bool:
    return os.path.lexists(os.path.join(directory, "config.json"))
