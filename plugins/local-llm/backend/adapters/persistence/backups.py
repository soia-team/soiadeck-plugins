"""Keep the last two copies of the database, taken before a new version first writes to it."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from pathlib import Path

_LOG = logging.getLogger("local_llm.backup")
_KEEP = 2
_INDEX = "index.json"


def _read_index(folder: Path) -> dict:
    try:
        document = json.loads((folder / _INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": None, "backups": []}
    rows = document.get("backups") if isinstance(document, dict) else None
    return {
        "version": document.get("version") if isinstance(document, dict) else None,
        "backups": [row for row in rows if isinstance(row, dict) and row.get("backup_id")] if rows else [],
    }


def _write_index(folder: Path, document: dict) -> None:
    staged = folder / f".{_INDEX}.{os.getpid()}"
    staged.write_text(json.dumps(document, indent=2), encoding="utf-8")
    os.chmod(staged, 0o600)
    os.replace(staged, folder / _INDEX)


def list_backups(folder: Path) -> list[dict]:
    return _read_index(folder)["backups"]


def backup_before_first_write(database: Path, folder: Path, *, version: str) -> bool:
    """Copy the database once per plugin version; return False when a needed copy failed."""
    if not database.is_file():
        return True
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    index = _read_index(folder)
    if index["version"] == version:
        return True
    now = int(time.time())
    backup_id = f"plugin-{now}-{os.getpid()}"
    target = folder / f"{backup_id}.db"
    staged = folder / f".{backup_id}.new"
    try:
        source = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True, timeout=5)
        try:
            copy = sqlite3.connect(staged)
            try:
                source.backup(copy)
                healthy = copy.execute("PRAGMA integrity_check(1)").fetchone()[0] == "ok"
            finally:
                copy.close()
        finally:
            source.close()
        if not healthy:
            raise sqlite3.DatabaseError("integrity check failed")
        os.chmod(staged, 0o600)
        os.replace(staged, target)
    except (OSError, sqlite3.Error) as exc:
        staged.unlink(missing_ok=True)
        _LOG.warning("database backup failed: %s", type(exc).__name__)
        return False
    row = {
        "backup_id": backup_id,
        "created_at": now,
        "size_bytes": target.stat().st_size,
        "reason": "before_update" if index["version"] else "first_takeover",
    }
    kept = [row, *index["backups"]][:_KEEP]
    _write_index(folder, {"version": version, "backups": kept})
    names = {item["backup_id"] for item in kept}
    for stale in folder.glob("plugin-*.db"):
        if stale.stem not in names:
            stale.unlink(missing_ok=True)
    _LOG.info("database backup written: id=%s reason=%s bytes=%d", backup_id, row["reason"], row["size_bytes"])
    return True
