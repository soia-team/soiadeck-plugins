"""Look into model directories for the settings page, without creating anything."""

from __future__ import annotations

import os
from pathlib import Path

from ..adapters import discover
from ..runtime_context import expand_user

_MAX_MODELS = 20


def _probe(raw: str) -> dict:
    path = expand_user(raw.strip()) if raw.strip() else ""
    row = {"dir": path, "exists": False, "readable": False, "count": 0, "size_gb": 0, "models": [], "truncated": False}
    if not path or not os.path.isdir(path):
        return {**row, "error": "not_found" if path else "empty_path"}
    row["exists"] = True
    try:
        # The scan treats an unreadable directory as an empty one, so check access first.
        with os.scandir(path) as entries:
            next(entries, None)
        found = discover.scan(Path(path))
    except OSError as exc:
        return {**row, "error": type(exc).__name__}
    models = [{"name": m["name"], "kind": m["kind"], "size_gb": m["size_gb"]} for m in found[:_MAX_MODELS]]
    return {
        **row,
        "readable": True,
        "count": len(found),
        "size_gb": round(sum(float(m["size_gb"]) for m in found), 1),
        "models": models,
        "truncated": len(found) > _MAX_MODELS,
        "error": None,
    }


def probe_directories(paths: list[str]) -> dict:
    readable = [Path(expand_user(raw.strip())) for raw in paths if raw.strip()]
    _models, duplicates = discover.scan_dirs(readable)
    return {"probes": [_probe(raw) for raw in paths], "duplicates": duplicates}
