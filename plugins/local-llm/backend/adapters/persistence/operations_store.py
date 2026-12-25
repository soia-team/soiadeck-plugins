"""Durable record of long tasks, used request keys and accepted chat messages."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ..write_gate import WriteGate

_VERSION = 1
_KEEP_S = 30 * 86400
_SCHEMA = (
    "CREATE TABLE operations (sequence INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL UNIQUE, "
    "kind TEXT NOT NULL, subject TEXT, state TEXT NOT NULL, request_key TEXT NOT NULL UNIQUE, "
    "request_digest TEXT NOT NULL, listed INTEGER NOT NULL, params_json TEXT NOT NULL, result_json TEXT, "
    "error_json TEXT, created_at INTEGER NOT NULL, started_at INTEGER, finished_at INTEGER)",
    "CREATE INDEX ix_operations__state ON operations(state)",
    "CREATE TABLE chat_messages (client_message_id TEXT PRIMARY KEY, request_digest TEXT NOT NULL, "
    "state TEXT NOT NULL, created_at INTEGER NOT NULL)",
    "CREATE TABLE marks (name TEXT PRIMARY KEY, value INTEGER NOT NULL)",
)
UNFINISHED = ("queued", "running")


class OperationsUnavailableError(RuntimeError):
    """The record cannot be used; without it a repeated request could run twice."""


class OperationsStore:
    def __init__(self, path: Path, gate: WriteGate):
        self._path = path
        self._gate = gate
        self._lock = threading.Lock()

    @contextlib.contextmanager
    def _connection(self, *, write: bool) -> Iterator[sqlite3.Connection]:
        try:
            if write:
                connection = sqlite3.connect(self._path, timeout=5, isolation_level=None)
            else:
                connection = sqlite3.connect(
                    f"{self._path.resolve().as_uri()}?mode=ro", uri=True, timeout=5, isolation_level=None
                )
            connection.row_factory = sqlite3.Row
            try:
                yield connection
            finally:
                connection.close()
        except sqlite3.IntegrityError:
            raise
        except (sqlite3.Error, OSError) as exc:
            raise OperationsUnavailableError(type(exc).__name__) from exc

    def prepare(self) -> None:
        """Create the file on first use; a damaged one is reported on every request instead."""
        with self._gate.writing(), self._lock:
            with self._connection(write=True) as db:
                os.chmod(self._path, 0o600)
                db.execute("PRAGMA journal_mode = WAL")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    db.execute("BEGIN IMMEDIATE")
                    for statement in _SCHEMA:
                        db.execute(statement)
                    db.execute(f"PRAGMA user_version = {_VERSION}")
                    db.execute("COMMIT")
                elif version != _VERSION:
                    raise OperationsUnavailableError("unknown_version")

    def _write(self, sql: str, params: tuple) -> int:
        with self._gate.writing(), self._lock, self._connection(write=True) as db:
            return db.execute(sql, params).rowcount

    def _rows(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._connection(write=False) as db:
            return [self._row(row) for row in db.execute(sql, params)]

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        for name in ("params", "result", "error"):
            raw = out.pop(f"{name}_json")
            out[name] = json.loads(raw) if raw else None
        return out

    def insert(self, row: dict[str, Any]) -> bool:
        """Reserve the request key; False means another request already used it."""
        try:
            self._write(
                "INSERT INTO operations(operation_id, kind, subject, state, request_key, request_digest, listed, "
                "params_json, created_at) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?, ?)",
                (
                    row["operation_id"],
                    row["kind"],
                    row["subject"],
                    row["request_key"],
                    row["request_digest"],
                    int(row["listed"]),
                    json.dumps(row["params"], ensure_ascii=False),
                    int(time.time()),
                ),
            )
        except sqlite3.IntegrityError:
            return False
        return True

    def start(self, operation_id: str) -> None:
        self._write(
            "UPDATE operations SET state = 'running', started_at = coalesce(started_at, ?) WHERE operation_id = ?",
            (int(time.time()), operation_id),
        )

    def finish(self, operation_id: str, state: str, *, result: dict | None, error: dict | None) -> None:
        self._write(
            "UPDATE operations SET state = ?, result_json = ?, error_json = ?, finished_at = ? "
            "WHERE operation_id = ? AND state IN ('queued', 'running')",
            (
                state,
                json.dumps(result, ensure_ascii=False) if result is not None else None,
                json.dumps(error, ensure_ascii=False) if error is not None else None,
                int(time.time()),
                operation_id,
            ),
        )

    def forget(self, operation_id: str) -> None:
        """Drop a request that was refused before it did anything, so its key stays usable."""
        self._write("DELETE FROM operations WHERE operation_id = ?", (operation_id,))

    def by_key(self, request_key: str) -> dict[str, Any] | None:
        return next(iter(self._rows("SELECT * FROM operations WHERE request_key = ?", (request_key,))), None)

    def by_id(self, operation_id: str) -> dict[str, Any] | None:
        rows = self._rows("SELECT * FROM operations WHERE operation_id = ? AND listed = 1", (operation_id,))
        return next(iter(rows), None)

    def recent(self, *, active: bool, limit: int) -> list[dict[str, Any]]:
        where = " AND state IN ('queued', 'running')" if active else ""
        return self._rows(f"SELECT * FROM operations WHERE listed = 1{where} ORDER BY sequence DESC LIMIT ?", (limit,))

    def unfinished(self) -> list[dict[str, Any]]:
        return self._rows("SELECT * FROM operations WHERE state IN ('queued', 'running') ORDER BY sequence")

    def accept_chat(self, client_message_id: str, digest: str) -> str:
        """Return ``new``, ``repeated`` or ``changed``; message text is never stored."""
        try:
            self._write(
                "INSERT INTO chat_messages VALUES (?, ?, 'accepted', ?)", (client_message_id, digest, int(time.time()))
            )
            return "new"
        except sqlite3.IntegrityError:
            with self._connection(write=False) as db:
                row = db.execute(
                    "SELECT request_digest FROM chat_messages WHERE client_message_id = ?", (client_message_id,)
                ).fetchone()
            return "repeated" if row is not None and row[0] == digest else "changed"

    def settle_chat(self, client_message_id: str, state: str) -> None:
        self._write("UPDATE chat_messages SET state = ? WHERE client_message_id = ?", (state, client_message_id))

    def due(self, name: str, interval_s: int) -> bool:
        """True at most once per interval, also across restarts."""
        now = int(time.time())
        changed = self._write(
            "INSERT INTO marks VALUES (?, ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value "
            "WHERE marks.value <= excluded.value - ? OR marks.value > excluded.value",
            (name, now, interval_s),
        )
        return changed > 0

    def prune(self) -> None:
        cutoff = int(time.time()) - _KEEP_S
        self._write("DELETE FROM operations WHERE finished_at < ?", (cutoff,))
        self._write("DELETE FROM chat_messages WHERE created_at < ?", (cutoff,))
