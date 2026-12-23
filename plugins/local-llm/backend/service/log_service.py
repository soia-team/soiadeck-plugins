"""List and read the logs of models and of this plugin, and nothing else."""

from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime
from pathlib import Path

from ..errors import ApiError
from ..redaction import redact
from ..runtime_context import current

_MODEL, _PLUGIN, _GATEWAY = "model", "plugin", "gateway"
_MAX_READ = 2 << 20
_MONTH = re.compile(r"\d{4}-\d{2}\Z")
_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class _File:
    def __init__(self, kind: str, root: Path, path: Path):
        self.path = path
        self.kind = _GATEWAY if kind == _PLUGIN and path.name == "gateway.log" else kind
        self.relative = path.relative_to(root)
        self.name = f"{kind}/{self.relative.as_posix()}"
        self.model = self.relative.parts[0] if kind == _MODEL and len(self.relative.parts) > 1 else None
        self.archived = any(_MONTH.match(part) for part in self.relative.parts[:-1])


def _roots() -> list[tuple[str, Path]]:
    context = current()
    models = Path(context.model_logs_dir) if context.model_logs_dir else context.data_dir / "model-logs"
    return [(_MODEL, models), (_PLUGIN, context.logs_dir)]


def _scan() -> list[_File]:
    """Collect real files only; a link to anywhere else is neither listed nor read."""
    found = []
    for kind, configured in _roots():
        if not configured.is_dir():
            continue
        root = configured.resolve()
        for folder, _dirs, names in os.walk(root, followlinks=False):
            for name in names:
                path = Path(folder, name)
                if name.endswith(".log") and not path.is_symlink() and path.is_file():
                    found.append(_File(kind, root, path))
    return sorted(found, key=lambda item: item.name)


def _tail_name(item: _File) -> str | None:
    """The name the host's own log interface knows this file by, if it can open it at all."""
    configured = current().model_logs_dir
    if item.kind != _MODEL or not configured:
        return None
    parts = Path(configured).parts
    if "logs" not in parts:
        return None
    below = parts[len(parts) - parts[::-1].index("logs") :]
    return "/".join((*below, *item.relative.parts))


def _describe(item: _File) -> dict:
    info = item.path.stat()
    return {
        "name": item.name,
        "kind": item.kind,
        "model": item.model,
        "size_bytes": info.st_size,
        "mtime": int(info.st_mtime),
        "tail_name": _tail_name(item),
    }


def _of_model(files: list[_File], model: str) -> list[_File]:
    wanted = {model, model.rsplit("/", 1)[-1]}
    return [item for item in files if item.model in wanted or item.path.stem in {f"serve_{w}" for w in wanted}]


def list_logs(model: str) -> dict:
    files = [item for item in _scan() if not item.archived]
    rows = [_describe(item) for item in (_of_model(files, model) if model else files)]
    return {"files": rows, "count": len(rows)}


def read_log(*, name: str, model: str, lines: int, level: str, since: str, grep: str, cursor: str) -> dict:
    everything = _scan()
    current_files = [item for item in everything if not item.archived]
    choices = _of_model(current_files, model) if model else current_files
    if not name:
        if not model:
            raise ApiError("request.invalid_query", "name or model is required", field="name")
        if not choices:
            return {"name": "", "content": "", "cursor": "", "files": [], "note": "no_model_log"}
        chosen = choices[0]
    else:
        # Compared with the scan result only, never joined to a directory.
        chosen = next((item for item in choices if item.name == name), None)
        if chosen is None:
            raise ApiError("resource.not_found", "No such log", resource="log")
    text, next_cursor = _read(chosen.path, cursor)
    kept = [line for line in redact(text).splitlines() if _matches(line, level, since, grep)]
    rotated = [
        {"name": item.name, "size_bytes": item.path.stat().st_size}
        for item in everything
        if item.archived and item.kind == chosen.kind and item.path.name.startswith(f"{chosen.path.stem}.")
        and chosen.path.parent in item.path.parents
    ]
    info = chosen.path.stat()
    return {
        "name": chosen.name,
        "content": "\n".join(kept if cursor else kept[-lines:]),
        "cursor": next_cursor,
        "files": [item.name for item in choices] if model else [],
        "note": None,
        "path": redact(chosen.path),
        "size_bytes": info.st_size,
        "mtime": int(info.st_mtime),
        "rotated": rotated,
        "rotated_bytes": sum(item["size_bytes"] for item in rotated),
    }


def _read(path: Path, cursor: str) -> tuple[str, str]:
    """Read what was added since *cursor*, or the end of the file when it was replaced."""
    with open(path, "rb") as handle:
        info = os.fstat(handle.fileno())
        start = _position(cursor, info.st_ino, info.st_size)
        fresh = start is None
        begin = max(0, info.st_size - _MAX_READ) if fresh else max(start, info.st_size - _MAX_READ)
        handle.seek(begin)
        raw = handle.read(_MAX_READ)
    if fresh and begin > 0:
        raw = raw.partition(b"\n")[2]
    end = begin + len(raw) if not fresh else info.st_size
    token = base64.urlsafe_b64encode(json.dumps([info.st_ino, end]).encode()).decode()
    return raw.decode("utf-8", "replace"), token


def _position(cursor: str, inode: int, size: int) -> int | None:
    if not cursor:
        return None
    try:
        known, offset = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except (ValueError, TypeError) as exc:
        raise ApiError("request.invalid_query", "cursor is not valid", field="cursor") from exc
    if type(offset) is not int or known != inode or not 0 <= offset <= size:
        return None
    return offset


def _matches(line: str, level: str, since: str, grep: str) -> bool:
    if grep and grep.lower() not in line.lower():
        return False
    if level:
        found = next((item for item in _LEVELS if item in line[:120].upper()), None)
        if found is None or _LEVELS.index(found) < _LEVELS.index(level):
            return False
    # Lines without a time, such as the rest of a traceback, are dropped by a time filter.
    return not since or line[: len(since)].replace("T", " ") >= since.replace("T", " ")


def check_since(value: str) -> str:
    if value:
        try:
            datetime.fromisoformat(value)
        except ValueError as exc:
            raise ApiError("request.invalid_query", "since must be a date or time", field="since") from exc
    return value
