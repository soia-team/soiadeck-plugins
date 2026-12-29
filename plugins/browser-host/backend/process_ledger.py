"""Owned browser process ledger with strict multi-field verification before signalling."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import logging
from pathlib import Path
import signal
import threading
import time
from typing import Any

from ._vendor.process_ledger_core import (
    LEDGER_FILENAME,
    LEDGER_SCHEMA,
    LiveProcessRow as _LiveProcessRow,
    SHA256_RE as _SHA256_RE,
    argument_tail,
    escalate_verified_process_groups,
    positive_int as _positive_int,
    process_started_at,
    read_ledger_document,
    read_live_processes,
    row_matches_identity,
    write_ledger_document,
)

_LOG = logging.getLogger("browser_host.process_ledger")

ROLE_BROWSER = "browser"
BROWSER_ENTRY_NAME = "browser-engine"


@dataclass(frozen=True, slots=True)
class LedgerProcessEntry:
    """One recorded browser process entry compatible with the host owned-process schema."""

    name: str
    role: str
    pid: int
    started_at: int
    argv_tail_sha256: str
    argv_tail_length: int
    recorded_at: int


def _parse_entry(raw: object) -> LedgerProcessEntry | None:
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    role = raw.get("role")
    pid = _positive_int(raw.get("pid"))
    started_at = _positive_int(raw.get("started_at"))
    digest = raw.get("argv_tail_sha256")
    length = _positive_int(raw.get("argv_tail_length"))
    recorded_at = _positive_int(raw.get("recorded_at"))
    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= 256
        or role != ROLE_BROWSER
        or pid is None
        or started_at is None
        or not isinstance(digest, str)
        or not _SHA256_RE.fullmatch(digest)
        or length is None
        or recorded_at is None
    ):
        return None
    return LedgerProcessEntry(
        name=name,
        role=ROLE_BROWSER,
        pid=pid,
        started_at=started_at,
        argv_tail_sha256=digest,
        argv_tail_length=length,
        recorded_at=recorded_at,
    )


def _matches_live_row(
    entry: LedgerProcessEntry, row: _LiveProcessRow, *, require_orphan: bool = False
) -> bool:
    return row_matches_identity(
        row=row,
        started_at=entry.started_at,
        argv_tail_length=entry.argv_tail_length,
        argv_tail_sha256=entry.argv_tail_sha256,
        require_orphan=require_orphan,
    )


class BrowserProcessLedger:
    """Persist and strictly verify owned Chromium process records under PLUGIN_DATA_DIR."""

    def __init__(self, data_root: Path) -> None:
        self._data_root = Path(data_root).resolve()
        self._path = self._data_root / LEDGER_FILENAME
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path

    def _read_raw_document(self) -> tuple[list[dict[str, Any]], bool]:
        doc, ok = read_ledger_document(self._path)
        if not ok:
            return [], False
        if doc is None:
            return [], True
        rows = doc["processes"]
        return [dict(item) for item in rows if isinstance(item, dict)], True

    def _write_rows(self, rows: list[dict[str, Any]]) -> None:
        write_ledger_document(self._path, {"schema": LEDGER_SCHEMA, "processes": rows})

    def read_browser_entries(self) -> list[LedgerProcessEntry]:
        with self._lock:
            rows, ok = self._read_raw_document()
            if not ok:
                return []
            return [entry for raw in rows if (entry := _parse_entry(raw)) is not None]

    def record_browser_process(
        self,
        pid: int,
        argv: list[str] | tuple[str, ...],
        *,
        name: str | None = None,
    ) -> LedgerProcessEntry | None:
        """Record a started Chromium process group leader with its exact start time and argv tail."""
        if not isinstance(pid, int) or pid <= 0:
            return None
        tail = argument_tail(argv)
        if not tail:
            return None
        entry_name = name or f"{BROWSER_ENTRY_NAME}-{pid}"
        started_at = process_started_at(pid)
        if started_at is None:
            _LOG.warning("browser ledger skip record: pid=%d reason=start_time_unreadable", pid)
            return None
        entry = LedgerProcessEntry(
            name=entry_name,
            role=ROLE_BROWSER,
            pid=pid,
            started_at=started_at,
            argv_tail_sha256=hashlib.sha256(tail).hexdigest(),
            argv_tail_length=len(tail),
            recorded_at=int(time.time()),
        )
        with self._lock:
            rows, ok = self._read_raw_document()
            kept = (
                [
                    row
                    for row in rows
                    if not (row.get("role") == ROLE_BROWSER and row.get("name") == entry_name)
                ]
                if ok
                else []
            )
            kept.append(asdict(entry))
            try:
                self._write_rows(kept)
            except OSError as exc:
                _LOG.warning("browser ledger write failed: error=%s", type(exc).__name__)
                return None
        return entry

    def clear_browser_process(self, *, pid: int | None = None, name: str | None = None) -> None:
        """Remove a closed browser process record while keeping other plugins' entries intact."""
        with self._lock:
            rows, ok = self._read_raw_document()
            if not ok or not rows:
                return
            kept: list[dict[str, Any]] = []
            for row in rows:
                if row.get("role") == ROLE_BROWSER:
                    if pid is not None and row.get("pid") == pid:
                        if name is None or row.get("name") == name:
                            continue
                    elif pid is None and name is not None and row.get("name") == name:
                        continue
                kept.append(row)
            if len(kept) == len(rows):
                return
            try:
                self._write_rows(kept)
            except OSError as exc:
                _LOG.warning("browser ledger clear failed: error=%s", type(exc).__name__)

    def cleanup_stale_browser_processes(self, *, grace_s: float = 2.0) -> int:
        """Stop verified orphaned browser process groups recorded in the ledger."""
        with self._lock:
            if not self._path.exists():
                _LOG.info("browser ledger absent; skipping stale cleanup")
                return 0
            entries = self.read_browser_entries()
            if not entries:
                return 0
        live = read_live_processes([entry.pid for entry in entries])
        if live is None:
            _LOG.warning("browser ledger cleanup skipped: process table unavailable")
            return 0
        verified: list[LedgerProcessEntry] = []
        for entry in entries:
            row = live.get(entry.pid)
            if row is None or row.zombie:
                self.clear_browser_process(pid=entry.pid, name=entry.name)
                continue
            if _matches_live_row(entry, row, require_orphan=True):
                verified.append(entry)
            else:
                _LOG.warning(
                    "browser ledger mismatch or live parent, skipping process: name=%s pid=%d ppid=%d",
                    entry.name,
                    entry.pid,
                    row.ppid,
                )
        if not verified:
            return 0
        remaining = escalate_verified_process_groups(
            verified,
            signals=((signal.SIGTERM, grace_s), (signal.SIGKILL, 1.0)),
            matches=lambda entry, row: _matches_live_row(entry, row, require_orphan=True),
            on_signal_error=lambda entry, _sig, exc: _LOG.warning(
                "stale browser signal failed: pid=%d error=%s", entry.pid, type(exc).__name__
            ),
            read_fn=read_live_processes,
        )
        stopped_count = 0
        remaining_pids = {e.pid for e in remaining}
        for entry in verified:
            if entry.pid not in remaining_pids:
                self.clear_browser_process(pid=entry.pid, name=entry.name)
                stopped_count += 1
        return stopped_count
