"""Open, create and verify the plugin database, and run commands against it."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ....redaction import redact_line
from ...write_gate import GATE
from ._shared import _guarded
from .repository import LlmRepository
from .schema import (
    APPLICATION_ID,
    CREATE_STATEMENTS,
    LEDGER_NAME,
    MODEL_CATALOG_DOMAIN,
    PLUGIN_ID,
    SCHEMA_CHECKSUM,
    SCHEMA_VERSION,
    SENTINEL_VALUE,
    LlmStoreError,
)

_LOG = logging.getLogger("local_llm.store")
_BUSY_TIMEOUT_S = 5.0
_LOG_INTERVAL_S = 300


def connect(path: str | os.PathLike[str], *, read_only: bool = False) -> sqlite3.Connection:
    if read_only:
        connection = sqlite3.connect(
            f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, timeout=_BUSY_TIMEOUT_S, isolation_level=None
        )
    else:
        connection = sqlite3.connect(path, timeout=_BUSY_TIMEOUT_S, isolation_level=None)
        connection.execute("PRAGMA synchronous = NORMAL")
        connection.execute("PRAGMA wal_autocheckpoint = 1000")
    connection.row_factory = sqlite3.Row
    return connection


def _normalize(sql: str) -> str:
    unquoted = re.sub(r'"([^"\\]*(?:\\.[^"\\]*)*)"', r"\1", sql)
    return re.sub(r"\s+", " ", unquoted).strip().lower()


def catalog_checksum(connection: sqlite3.Connection) -> str:
    """Digest every table and index definition, independent of quoting and spacing."""
    rows = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' AND sql IS NOT NULL ORDER BY type, name"
    ).fetchall()
    payload = [
        {"type": row[0], "name": row[1], "table": row[2], "sql": _normalize(row[3])} for row in rows
    ]
    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def verify_schema(connection: sqlite3.Connection) -> None:
    """Accept exactly the version 6 layout; anything else is reported, never changed."""
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    application = connection.execute("PRAGMA application_id").fetchone()[0]
    if application != APPLICATION_ID:
        raise LlmStoreError("not_a_model_database")
    if version < SCHEMA_VERSION:
        raise LlmStoreError("schema_too_old")
    if version > SCHEMA_VERSION:
        raise LlmStoreError("schema_too_new")
    if catalog_checksum(connection) != SCHEMA_CHECKSUM:
        raise LlmStoreError("schema_mismatch")
    last = connection.execute(
        "SELECT version, checksum, sentinel FROM t_llm_schema_migrations ORDER BY version DESC LIMIT 1"
    ).fetchone()
    if last is None or tuple(last) != (SCHEMA_VERSION, SCHEMA_CHECKSUM, SENTINEL_VALUE):
        raise LlmStoreError("schema_mismatch")


def create_database(path: Path, *, app_version: str, now: int) -> None:
    """Build a new database beside the target and move it into place when complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(f".{path.name}.{os.getpid()}.new")
    _remove_database(staged)
    connection = sqlite3.connect(staged, isolation_level=None)
    try:
        os.chmod(staged, 0o600)
        connection.execute("PRAGMA page_size = 4096")
        connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
        connection.execute("BEGIN IMMEDIATE")
        for statement in CREATE_STATEMENTS:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO t_llm_schema_migrations(version, checksum, sentinel, applied_at, name, app_version) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (SCHEMA_VERSION, SCHEMA_CHECKSUM, SENTINEL_VALUE, now, LEDGER_NAME, app_version),
        )
        connection.execute(
            "INSERT INTO t_plugin_revisions(plugin_id, domain_id, version, db_instance_id, restore_generation) "
            "VALUES (?, ?, 0, ?, 0)",
            (PLUGIN_ID, MODEL_CATALOG_DOMAIN, str(uuid.uuid4())),
        )
        connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.execute("COMMIT")
        verify_schema(connection)
        connection.execute("PRAGMA journal_mode = WAL")
    finally:
        connection.close()
    os.replace(staged, path)
    _remove_database(staged)


def _remove_database(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)


class _LlmStoreCore:
    """Connections are per call; the write lock keeps one writer inside this process."""

    def __init__(self, db_path: str | os.PathLike[str]):
        self._db_path = Path(db_path)
        self._startup_error: str | None = "not_opened"
        self._write_lock = threading.Lock()
        self._last_log: dict[str, float] = {}
        self._machine_key: Callable[[], str | None] | None = None

    @property
    def path(self) -> Path:
        return self._db_path

    @property
    def startup_error(self) -> str | None:
        return self._startup_error

    def open_for_read(self) -> None:
        """Check an existing database without changing it; an absent one is not an error yet."""
        if not self._db_path.is_file():
            self._startup_error = "not_created"
            return
        self._check(read_only=True)

    def open_for_write(self, *, app_version: str) -> None:
        """Create a missing database, or adopt a version 6 one as it is."""
        if not self._db_path.exists():
            try:
                create_database(self._db_path, app_version=app_version, now=int(time.time()))
            except (OSError, sqlite3.Error, LlmStoreError) as error:
                self._startup_error = "create_failed"
                self._log("create", error)
                return
        self._check(read_only=False)

    def block(self, reason: str) -> None:
        """Refuse every use; the page shows *reason*."""
        self._startup_error = reason

    def _check(self, *, read_only: bool) -> None:
        try:
            connection = connect(self._db_path, read_only=read_only)
            try:
                verify_schema(connection)
                if not read_only:
                    connection.execute("PRAGMA journal_mode = WAL")
            finally:
                connection.close()
        except LlmStoreError as error:
            self._startup_error = error.code
            self._log("open", error)
        except (OSError, sqlite3.Error) as error:
            self._startup_error = "unreadable"
            self._log("open", error)
        else:
            self._startup_error = None

    def _require_ready(self) -> None:
        if self._startup_error is not None:
            raise LlmStoreError(self._startup_error)

    def _command(self, fn: Callable[[LlmRepository, int], Any]) -> Any:
        self._require_ready()
        with GATE.writing(), self._write_lock:
            connection = connect(self._db_path)
            try:
                connection.execute("BEGIN IMMEDIATE")
                try:
                    result = fn(LlmRepository(connection), int(time.time()))
                except BaseException:
                    connection.execute("ROLLBACK")
                    raise
                connection.execute("COMMIT")
                return result
            finally:
                connection.close()

    def _read(self, fn: Callable[[LlmRepository], Any]) -> Any:
        self._require_ready()
        connection = connect(self._db_path)
        try:
            connection.execute("BEGIN")
            try:
                return fn(LlmRepository(connection))
            finally:
                connection.execute("ROLLBACK")
        finally:
            connection.close()

    def _log(self, where: str, exc: BaseException) -> None:
        now = time.time()
        if now - self._last_log.get(where, 0) < _LOG_INTERVAL_S:
            return
        self._last_log[where] = now
        _LOG.warning("store %s failed: %s", where, redact_line(f"{type(exc).__name__}: {exc}", limit=240))

    def machine_key(self) -> str | None:
        """Identify this machine's memory budget, which cached fit verdicts depend on."""
        return self._machine_key() if self._machine_key is not None else None

    def bind_machine_key(self, read: Callable[[], str | None]) -> None:
        self._machine_key = read

    @_guarded(False)
    def available(self) -> bool:
        """Report whether the database opened and has the expected layout."""
        return self._startup_error is None
