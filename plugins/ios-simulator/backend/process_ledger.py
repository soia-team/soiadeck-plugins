"""Atomic 0600 ledger tracking plugin-owned recordVideo PIDs and booted simulator UDIDs."""

from __future__ import annotations

import calendar
from dataclasses import asdict, dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import threading
import time
from typing import Any

_LOG = logging.getLogger("ios_simulator.process_ledger")

LEDGER_SCHEMA = "soiadeck.plugin-owned-processes/1"
LEDGER_FILENAME = "owned-processes.json"
ROLE_RECORDING = "ios-sim-recording"
_MAX_LEDGER_BYTES = 256 * 1024
_MAX_LEDGER_ENTRIES = 128
_START_TOLERANCE_S = 1
_SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_MONTHS = {
    name: idx
    for idx, name in enumerate(
        "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
        start=1,
    )
}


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


@dataclass(frozen=True)
class _LiveProcessRow:
    pid: int
    ppid: int
    uid: int
    pgid: int
    zombie: bool
    started_at: int
    command: bytes


def argument_tail(argv: list[str] | tuple[str, ...]) -> bytes:
    """Return the argv tail bytes matching the trailing slice of ``ps -ww -o command=``."""
    return " ".join(str(part) for part in argv[1:]).encode("utf-8", "surrogateescape")


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def _parse_start_epoch(fields: list[bytes]) -> int | None:
    try:
        _weekday, month, day, clock, year = (item.decode("ascii") for item in fields)
        hour, minute, second = (int(part) for part in clock.split(":"))
        return int(
            calendar.timegm(
                (int(year), _MONTHS[month], int(day), hour, minute, second, 0, 0, 0)
            )
        )
    except (KeyError, OverflowError, UnicodeDecodeError, ValueError):
        return None


def read_live_processes(pids: list[int] | set[int]) -> dict[int, _LiveProcessRow] | None:
    """Query process metadata via ``ps``; return None if unreadable."""
    clean_pids = sorted({int(pid) for pid in pids if isinstance(pid, int) and pid > 0})
    if not clean_pids:
        return {}
    try:
        proc = subprocess.run(
            [
                "ps",
                "-ww",
                "-o",
                "pid=,ppid=,uid=,pgid=,stat=,lstart=,command=",
                "-p",
                ",".join(str(pid) for pid in clean_pids),
            ],
            capture_output=True,
            timeout=2.0,
            check=False,
            shell=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode not in (0, 1) or (proc.returncode and proc.stderr.strip()):
        return None
    rows: dict[int, _LiveProcessRow] = {}
    for line in proc.stdout.splitlines():
        parts = line.split(None, 10)
        if len(parts) < 10:
            continue
        started_at = _parse_start_epoch(parts[5:10])
        if started_at is None:
            return None
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            uid = int(parts[2])
            pgid = int(parts[3])
        except ValueError:
            return None
        rows[pid] = _LiveProcessRow(
            pid=pid,
            ppid=ppid,
            uid=uid,
            pgid=pgid,
            zombie=parts[4].startswith(b"Z"),
            started_at=started_at,
            command=parts[10] if len(parts) > 10 else b"",
        )
    return rows


def process_started_at(pid: int) -> int | None:
    """Read UTC start epoch second for a live process, or None when unreadable."""
    rows = read_live_processes([pid])
    if rows is None:
        return None
    row = rows.get(pid)
    return row.started_at if row is not None and not row.zombie else None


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
    if row.zombie or row.uid != os.getuid() or row.pgid != row.pid:
        return False
    if require_orphan and row.ppid != 1:
        return False
    if row.pid in (1, os.getpid(), os.getppid(), os.getpgid(0)):
        return False
    if abs(row.started_at - entry.started_at) > _START_TOLERANCE_S:
        return False
    length = entry.argv_tail_length
    if length <= 0 or length > len(row.command):
        return False
    return hashlib.sha256(row.command[-length:]).hexdigest() == entry.argv_tail_sha256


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
        try:
            fd = os.open(self._path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            return [], [], True
        except OSError:
            return [], [], False
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077
                or info.st_size > _MAX_LEDGER_BYTES
            ):
                return [], [], False
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                doc = json.loads(handle.read(_MAX_LEDGER_BYTES + 1))
        except (OSError, ValueError):
            return [], [], False
        finally:
            if fd >= 0:
                os.close(fd)
        if not isinstance(doc, dict) or doc.get("schema") != LEDGER_SCHEMA:
            return [], [], False
        rows = doc.get("processes")
        if not isinstance(rows, list) or len(rows) > _MAX_LEDGER_ENTRIES:
            return [], [], False
        raw_devices = doc.get("managed_devices")
        devices = (
            [str(item) for item in raw_devices if isinstance(item, str) and item.strip()]
            if isinstance(raw_devices, list)
            else []
        )
        return [dict(item) for item in rows if isinstance(item, dict)], devices, True

    def _write_document(self, rows: list[dict[str, Any]], managed_devices: list[str]) -> None:
        self._data_root.mkdir(parents=True, exist_ok=True)
        staged = self._path.with_name(f".{self._path.name}.{os.getpid()}.tmp")
        payload = json.dumps(
            {
                "schema": LEDGER_SCHEMA,
                "processes": rows,
                "managed_devices": sorted(set(managed_devices)),
            },
            separators=(",", ":"),
        ).encode("utf-8")
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            view = memoryview(payload)
            written = 0
            while written < len(payload):
                written += os.write(fd, view[written:])
            os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(staged, 0o600)
        os.replace(staged, self._path)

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
        for entry in verified:
            try:
                os.killpg(entry.pid, signal.SIGINT)
            except OSError:
                continue
        deadline = time.monotonic() + max(0.1, grace_s)
        remaining = list(verified)
        while remaining and time.monotonic() < deadline:
            time.sleep(0.05)
            rows_now = read_live_processes([e.pid for e in remaining])
            if rows_now is None:
                return 0
            remaining = [
                e for e in remaining if (r := rows_now.get(e.pid)) is not None and _matches_live_row(e, r, require_orphan=True)
            ]
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if not remaining:
                break
            rows_now = read_live_processes([e.pid for e in remaining])
            if rows_now is None:
                break
            for entry in remaining:
                row = rows_now.get(entry.pid)
                if row is not None and _matches_live_row(entry, row, require_orphan=True):
                    try:
                        os.killpg(entry.pid, sig)
                    except OSError:
                        pass
            step_deadline = time.monotonic() + 1.0
            while remaining and time.monotonic() < step_deadline:
                time.sleep(0.05)
                rows_now = read_live_processes([e.pid for e in remaining])
                if rows_now is None:
                    break
                remaining = [
                    e for e in remaining if (r := rows_now.get(e.pid)) is not None and _matches_live_row(e, r, require_orphan=True)
                ]
        stopped_count = 0
        remaining_pids = {e.pid for e in remaining}
        for entry in verified:
            if entry.pid not in remaining_pids:
                self.clear_recording_process(pid=entry.pid, name=entry.name)
                stopped_count += 1
        return stopped_count
