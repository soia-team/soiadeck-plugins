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


def has_config(directory: str) -> bool:
    """A dangling link counts, so that it is reported as unreadable."""
    return os.path.lexists(os.path.join(directory, "config.json"))


def declared_code_file(model_dir: str) -> str | None:
    """Return the declared file relative to the model; None without one or without config.json."""
    if not has_config(model_dir):
        return None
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
    that is a model itself counts as well. A folder that cannot be listed is passed over: the
    server runs as the same user and cannot find models in it either.
    """
    found = [directory] if has_config(directory) else []
    for child in _folders(directory):
        if has_config(child):
            found.append(child)
            continue
        if os.path.basename(child).startswith("models--"):
            found += [item for item in _snapshots(child) if has_config(item)]
        found += [item for item in _folders(child) if has_config(item)]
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
    except OSError:
        return []
    paths = [os.path.join(directory, name) for name in names if hidden or not name.startswith(".")]
    return [path for path in paths if os.path.isdir(path)]
