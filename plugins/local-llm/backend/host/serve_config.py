"""Read models.json and the paths models live in."""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path

from ..adapters import discover
from ..runtime_context import current, expand_user
from .commands import TCP

_LOG = logging.getLogger("local_llm.config")
_DRAFT_FLAG = re.compile(r"--draft-model[= ]+(\S+)")


def _norm(path: str | None) -> str | None:
    return os.path.normpath(expand_user(path)) if path else None


def _entries() -> list[dict]:
    path = current().models_conf
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        _LOG.warning("models.json is not readable: %s", type(exc).__name__)
        return []
    rows = document.get("configs") if isinstance(document, dict) else None
    if isinstance(rows, dict):
        rows = [{"config": name, **(row if isinstance(row, dict) else {})} for name, row in rows.items()]
    return [row for row in rows or [] if isinstance(row, dict)]


def _spec(row: dict) -> dict:
    draft = row.get("draft") or ""
    if not draft:
        match = _DRAFT_FLAG.search(row.get("cmd") or "")
        draft = match.group(1) if match else ""
    model = _norm(row.get("path"))
    spec = {"port": row.get("port"), "model": model, "draft": _norm(draft), "engine": row.get("engine") or None}
    model_id = row.get("model_id")
    if isinstance(model_id, str) and model_id.strip():
        spec["model_id"] = model_id.strip()
    elif spec["engine"] == "omlx" and model:
        spec["model_id"] = os.path.basename(model)
    return spec


class ServeConfigAdapter:
    """Launch configurations by name, re-read when the file changes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cache: tuple[object, dict[str, dict]] | None = None

    def specs(self) -> dict[str, dict]:
        try:
            info = current().models_conf.stat()
            key: object = (info.st_mtime_ns, info.st_size, info.st_ino)
        except OSError:
            key = None
        with self._lock:
            if self._cache is None or self._cache[0] != key:
                specs = {}
                for row in _entries():
                    name = str(row.get("config") or "").strip()
                    if name:
                        specs[name] = _spec(row)
                self._cache = (key, specs)
            return {name: dict(spec) for name, spec in self._cache[1].items()}

    def port_for(self, config):
        return (self.specs().get(config) or {}).get("port")

    def config_for_model(self, path):
        target = _norm(path)
        specs = self.specs()
        exact = next((name for name, spec in specs.items() if spec["model"] and spec["model"] == target), None)
        if exact is not None or not target:
            return exact
        return next(
            (
                name
                for name, spec in specs.items()
                if spec["model"] and os.path.dirname(spec["model"]) == target and os.path.isfile(spec["model"])
            ),
            None,
        )


def service_rows() -> list[dict]:
    """One row per launch configuration, with whether its port is in use."""
    snap = TCP.read()
    rows = []
    for item in _entries():
        port = item.get("port")
        listening = str(port) in snap["listen"] if type(port) is int and not snap.get("error") else None
        rows.append(
            {
                "name": item.get("config"),
                "path": item.get("path"),
                "engine": item.get("engine"),
                "port": port,
                "size_gb": item.get("size_gb"),
                "draft": item.get("draft") or None,
                "listening": listening,
            }
        )
    return rows


class ModelPathsAdapter:
    def configured_dirs(self):
        return current().models_dirs

    def startup_dirs(self):
        return current().models_dirs

    def default_dir(self):
        return next(iter(current().models_dirs), "")

    def home(self):
        return current().user_home

    def models_conf(self):
        return str(current().models_conf)

    def is_model_dir(self, path):
        return discover.has_model_weights(path)

    def models_under(self, root):
        return discover.found_models(Path(root))


def model_key(path: str | None) -> str | None:
    """Name a model the way the catalog does, from the path a process was started with."""
    normal = _norm(path)
    if not normal:
        return None
    return discover.name_for_path(normal, current().models_dirs) or os.path.basename(normal)
