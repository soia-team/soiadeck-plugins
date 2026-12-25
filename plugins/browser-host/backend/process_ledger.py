"""Owned browser process ledger with strict multi-field verification before signalling."""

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

_LOG = logging.getLogger("browser_host.process_ledger")

LEDGER_SCHEMA = "soiadeck.plugin-owned-processes/1"
LEDGER_FILENAME = "owned-processes.json"
ROLE_BROWSER = "browser"
BROWSER_ENTRY_NAME = "browser-engine"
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


@dataclass(frozen=True, slots=True)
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
    """Query process metadata via ``ps``; return None if the process table cannot be read."""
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
    """Read the UTC start epoch second for a live process, or None when unreadable."""
    rows = read_live_processes([pid])
    if rows is None:
        return None
    row = rows.get(pid)
    return row.started_at if row is not None and not row.zombie else None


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
    if row.zombie:
        return False
    if row.uid != os.getuid():
        return False
    if row.pgid != row.pid:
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
        try:
            fd = os.open(self._path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            return [], True
        except OSError:
            return [], False
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077
                or info.st_size > _MAX_LEDGER_BYTES
            ):
                return [], False
            with os.fdopen(fd, "rb") as handle:
                fd = -1
                doc = json.loads(handle.read(_MAX_LEDGER_BYTES + 1))
        except (OSError, ValueError):
            return [], False
        finally:
            if fd >= 0:
                os.close(fd)
        if not isinstance(doc, dict) or doc.get("schema") != LEDGER_SCHEMA:
            return [], False
        rows = doc.get("processes")
        if not isinstance(rows, list) or len(rows) > _MAX_LEDGER_ENTRIES:
            return [], False
        return [dict(item) for item in rows if isinstance(item, dict)], True

    def _write_rows(self, rows: list[dict[str, Any]]) -> None:
        self._data_root.mkdir(parents=True, exist_ok=True)
        staged = self._path.with_name(f".{self._path.name}.{os.getpid()}.tmp")
        payload = json.dumps(
            {"schema": LEDGER_SCHEMA, "processes": rows},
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
        entry_name = name or f"{BROWSER_ENTRY_NAME}-{os.getpid()}"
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
        """Stop verified orphaned browser process groups recorded in the ledger; never touch live-parent or unverified PIDs."""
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
        for entry in verified:
            try:
                os.killpg(entry.pid, signal.SIGTERM)
            except ProcessLookupError:
                continue
            except OSError as exc:
                _LOG.warning("stale browser SIGTERM failed: pid=%d error=%s", entry.pid, type(exc).__name__)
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
        if remaining:
            rows_now = read_live_processes([e.pid for e in remaining])
            if rows_now is not None:
                for entry in remaining:
                    row = rows_now.get(entry.pid)
                    if row is not None and _matches_live_row(entry, row, require_orphan=True):
                        try:
                            os.killpg(entry.pid, signal.SIGKILL)
                        except OSError:
                            pass
            kill_deadline = time.monotonic() + 1.0
            while remaining and time.monotonic() < kill_deadline:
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
                self.clear_browser_process(pid=entry.pid, name=entry.name)
                stopped_count += 1
        return stopped_count
