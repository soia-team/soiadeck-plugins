"""Atomic 0600 ledger tracking plugin-owned recordVideo PIDs and booted simulator UDIDs."""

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

_LOG = logging.getLogger("ios_simulator.process_ledger")

ROLE_RECORDING = "ios-sim-recording"


@dataclass(frozen=True)
class LedgerRecordingEntry:
    """One recorded recordVideo process group entry."""

    name: str
    role: str
    pid: int
    started_at: int
    argv_tail_sha256: str
    argv_tail_length: int
    recorded_at: int
    session_id: str = ""
    udid: str = ""
    output_path: str = ""


def _parse_entry(raw: object) -> LedgerRecordingEntry | None:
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
        or role != ROLE_RECORDING
        or pid is None
        or started_at is None
        or not isinstance(digest, str)
        or not _SHA256_RE.fullmatch(digest)
        or length is None
        or recorded_at is None
    ):
        return None
    return LedgerRecordingEntry(
        name=name,
        role=ROLE_RECORDING,
        pid=pid,
        started_at=started_at,
        argv_tail_sha256=digest,
        argv_tail_length=length,
        recorded_at=recorded_at,
        session_id=str(raw.get("session_id") or ""),
        udid=str(raw.get("udid") or ""),
        output_path=str(raw.get("output_path") or ""),
    )


def _matches_live_row(
    entry: LedgerRecordingEntry,
    row: _LiveProcessRow,
    *,
    require_orphan: bool = False,
) -> bool:
    return row_matches_identity(
        row=row,
        started_at=entry.started_at,
        argv_tail_length=entry.argv_tail_length,
        argv_tail_sha256=entry.argv_tail_sha256,
        require_orphan=require_orphan,
    )


class SimulatorProcessLedger:
    """Persist and verify recordVideo processes and plugin-booted simulator UDIDs."""

    def __init__(self, data_root: Path) -> None:
        self._data_root = Path(data_root).resolve()
        self._path = self._data_root / LEDGER_FILENAME
        self._lock = threading.RLock()

    @property
    def path(self) -> Path:
        return self._path

    def _read_raw_document(self) -> tuple[list[dict[str, Any]], list[str], bool]:
        doc, ok = read_ledger_document(self._path)
        if not ok:
            return [], [], False
        if doc is None:
            return [], [], True
        rows = doc["processes"]
        raw_devices = doc.get("managed_devices")
        devices = (
            [str(item) for item in raw_devices if isinstance(item, str) and item.strip()]
            if isinstance(raw_devices, list)
            else []
        )
        return [dict(item) for item in rows if isinstance(item, dict)], devices, True

    def _write_document(self, rows: list[dict[str, Any]], managed_devices: list[str]) -> None:
        write_ledger_document(
            self._path,
            {
                "schema": LEDGER_SCHEMA,
                "processes": rows,
                "managed_devices": sorted(set(managed_devices)),
            },
        )

    def read_recording_entries(self) -> list[LedgerRecordingEntry]:
        with self._lock:
            rows, _devices, ok = self._read_raw_document()
            if not ok:
                return []
            return [entry for raw in rows if (entry := _parse_entry(raw)) is not None]

    def list_booted_devices(self) -> list[str]:
        with self._lock:
            _rows, devices, ok = self._read_raw_document()
            return list(devices) if ok else []

    def record_booted_device(self, udid: str) -> None:
        """Track a simulator UDID booted by this plugin so exit cleanup stays scoped."""
        cleaned = udid.strip()
        if not cleaned:
            return
        with self._lock:
            rows, devices, ok = self._read_raw_document()
            if not ok:
                rows, devices = [], []
            if cleaned not in devices:
                devices.append(cleaned)
                try:
                    self._write_document(rows, devices)
                except OSError as exc:
                    _LOG.warning("ledger write booted device failed: error=%s", type(exc).__name__)

    def clear_booted_device(self, udid: str) -> None:
        """Remove a simulator UDID from the managed booted list."""
        cleaned = udid.strip()
        if not cleaned:
            return
        with self._lock:
            rows, devices, ok = self._read_raw_document()
            if not ok or cleaned not in devices:
                return
            kept = [item for item in devices if item != cleaned]
            try:
                self._write_document(rows, kept)
            except OSError as exc:
                _LOG.warning("ledger clear booted device failed: error=%s", type(exc).__name__)

    def record_recording_process(
        self,
        pid: int,
        argv: list[str] | tuple[str, ...],
        *,
        session_id: str,
        udid: str,
        output_path: str,
        name: str | None = None,
    ) -> LedgerRecordingEntry | None:
        """Record a started recordVideo process group leader."""
        if not isinstance(pid, int) or pid <= 0:
            return None
        tail = argument_tail(argv)
        if not tail:
            return None
        entry_name = name or f"recording-{session_id}-{pid}"
        started_at = process_started_at(pid)
        if started_at is None:
            return None
        entry = LedgerRecordingEntry(
            name=entry_name,
            role=ROLE_RECORDING,
            pid=pid,
            started_at=started_at,
            argv_tail_sha256=hashlib.sha256(tail).hexdigest(),
            argv_tail_length=len(tail),
            recorded_at=int(time.time()),
            session_id=session_id,
            udid=udid,
            output_path=output_path,
        )
        with self._lock:
            rows, devices, ok = self._read_raw_document()
            kept = (
                [row for row in rows if not (row.get("role") == ROLE_RECORDING and row.get("name") == entry_name)]
                if ok
                else []
            )
            kept.append(asdict(entry))
            try:
                self._write_document(kept, devices if ok else [])
            except OSError as exc:
                _LOG.warning("ledger write recording failed: error=%s", type(exc).__name__)
                return None
        return entry

    def clear_recording_process(self, *, pid: int | None = None, name: str | None = None) -> None:
        """Remove a stopped recordVideo entry without dropping other entries."""
        with self._lock:
            rows, devices, ok = self._read_raw_document()
            if not ok or not rows:
                return
            kept: list[dict[str, Any]] = []
            for row in rows:
                if row.get("role") == ROLE_RECORDING:
                    if pid is not None and row.get("pid") == pid:
                        if name is None or row.get("name") == name:
                            continue
                    elif pid is None and name is not None and row.get("name") == name:
                        continue
                kept.append(row)
            if len(kept) == len(rows):
                return
            try:
                self._write_document(kept, devices)
            except OSError as exc:
                _LOG.warning("ledger clear recording failed: error=%s", type(exc).__name__)

    def cleanup_stale_recordings(self, *, grace_s: float = 2.0) -> int:
        """Stop verified orphaned recordVideo process groups from an earlier crash."""
        with self._lock:
            if not self._path.exists():
                return 0
            entries = self.read_recording_entries()
            if not entries:
                return 0
        live = read_live_processes([entry.pid for entry in entries])
        if live is None:
            return 0
        verified: list[LedgerRecordingEntry] = []
        for entry in entries:
            row = live.get(entry.pid)
            if row is None or row.zombie:
                self.clear_recording_process(pid=entry.pid, name=entry.name)
                continue
            if _matches_live_row(entry, row, require_orphan=True):
                verified.append(entry)
        if not verified:
            return 0
        # SIGINT lets simctl finalize the MP4 container before escalating.
        remaining = escalate_verified_process_groups(
            verified,
            signals=((signal.SIGINT, grace_s), (signal.SIGTERM, 1.0), (signal.SIGKILL, 1.0)),
            matches=lambda entry, row: _matches_live_row(entry, row, require_orphan=True),
            read_fn=read_live_processes,
        )
        stopped_count = 0
        remaining_pids = {e.pid for e in remaining}
        for entry in verified:
            if entry.pid not in remaining_pids:
                self.clear_recording_process(pid=entry.pid, name=entry.name)
                stopped_count += 1
        return stopped_count
