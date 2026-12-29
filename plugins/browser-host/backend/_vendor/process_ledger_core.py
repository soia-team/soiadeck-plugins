"""Shared pure-stdlib owned-process ledger verification and atomic 0600 persistence."""

from __future__ import annotations

import calendar
from collections.abc import Callable, Iterable
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import time
from typing import Any

LEDGER_SCHEMA = "soiadeck.plugin-owned-processes/1"
LEDGER_FILENAME = "owned-processes.json"
MAX_LEDGER_BYTES = 256 * 1024
MAX_LEDGER_ENTRIES = 128
START_TOLERANCE_S = 1
SHA256_RE = re.compile(r"[0-9a-f]{64}\Z")
_MONTHS = {
    name: idx
    for idx, name in enumerate(
        "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(),
        start=1,
    )
}


@dataclass(frozen=True)
class LiveProcessRow:
    """Snapshot of one live OS process row returned by ``ps``."""

    pid: int
    ppid: int
    uid: int
    pgid: int
    zombie: bool
    started_at: int | None
    command: bytes


def argument_tail(argv: list[str] | tuple[str, ...]) -> bytes:
    """Return argv tail bytes matching the trailing slice of ``ps -ww -o command=``."""
    return " ".join(str(part) for part in argv[1:]).encode("utf-8", "surrogateescape")


def positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def parse_start_epoch(fields: list[bytes]) -> int | None:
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


def command_tail_matches(
    command: bytes,
    tail_length: int,
    tail_sha256: str,
    *,
    require_boundary: bool = False,
) -> bool:
    """Verify the trailing slice of ``ps`` command matches the recorded SHA-256."""
    if tail_length <= 0 or len(command) < tail_length:
        return False
    if require_boundary and len(command) > tail_length:
        if command[-tail_length - 1 : -tail_length] != b" ":
            return False
    return hashlib.sha256(command[-tail_length:]).hexdigest() == tail_sha256


def read_live_processes(
    pids: Iterable[int],
    *,
    timeout_s: float = 2.0,
) -> dict[int, LiveProcessRow] | None:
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
            timeout=timeout_s,
            check=False,
            shell=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC0"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode not in (0, 1) or (proc.returncode and proc.stderr.strip()):
        return None
    rows: dict[int, LiveProcessRow] = {}
    for line in proc.stdout.splitlines():
        parts = line.split(None, 10)
        if len(parts) < 10:
            continue
        started_at = parse_start_epoch(parts[5:10])
        if started_at is None:
            return None
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            uid = int(parts[2])
            pgid = int(parts[3])
        except ValueError:
            return None
        rows[pid] = LiveProcessRow(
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


def alive(pid: int | None) -> bool:
    """Cheap liveness check without proving ownership."""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def process_group(pid: int) -> int:
    try:
        return os.getpgid(pid)
    except OSError:
        return -1


def row_matches_identity(
    *,
    row: LiveProcessRow,
    started_at: int,
    argv_tail_length: int,
    argv_tail_sha256: str,
    require_orphan: bool = False,
    start_tolerance_s: int = START_TOLERANCE_S,
) -> bool:
    """Strict multi-field verification before signalling a recorded process group."""
    if row.zombie or row.uid != os.getuid() or row.pgid != row.pid:
        return False
    if require_orphan and row.ppid != 1:
        return False
    if row.pid in (1, os.getpid(), os.getppid(), os.getpgid(0)):
        return False
    if row.started_at is None or abs(row.started_at - started_at) > start_tolerance_s:
        return False
    return command_tail_matches(row.command, argv_tail_length, argv_tail_sha256)


def read_ledger_document(path: Path) -> tuple[dict[str, Any] | None, bool]:
    """Read and validate a 0600 non-symlink ledger file; returns (doc, ok)."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None, True
    except OSError:
        return None, False
    try:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_size > MAX_LEDGER_BYTES
        ):
            return None, False
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            doc = json.loads(handle.read(MAX_LEDGER_BYTES + 1))
    except (OSError, ValueError):
        return None, False
    finally:
        if fd >= 0:
            os.close(fd)
    if not isinstance(doc, dict) or doc.get("schema") != LEDGER_SCHEMA:
        return None, False
    rows = doc.get("processes")
    if not isinstance(rows, list) or len(rows) > MAX_LEDGER_ENTRIES:
        return None, False
    return doc, True


def write_ledger_document(path: Path, payload: dict[str, Any]) -> None:
    """Atomically write a 0600 ledger JSON document with fsync."""
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        view = memoryview(raw)
        written = 0
        while written < len(raw):
            written += os.write(fd, view[written:])
        os.fsync(fd)
    finally:
        os.close(fd)
    if os.name != "nt":
        os.chmod(staged, 0o600)
    os.replace(staged, path)


def escalate_verified_process_groups(
    verified: list[Any],
    *,
    signals: tuple[tuple[signal.Signals, float], ...],
    matches: Callable[[Any, LiveProcessRow], bool],
    on_signal_error: Callable[[Any, signal.Signals, OSError], None] | None = None,
    poll_interval_s: float = 0.05,
    read_fn: Callable[[Iterable[int]], dict[int, LiveProcessRow] | None] = read_live_processes,
) -> list[Any]:
    """Send escalating signals to verified process groups using a monotonic deadline."""
    remaining = list(verified)
    for signum, wait_s in signals:
        if not remaining:
            break
        rows_before = read_fn([entry.pid for entry in remaining])
        if rows_before is None:
            return []
        for entry in remaining:
            row = rows_before.get(entry.pid)
            if row is not None and matches(entry, row):
                try:
                    os.killpg(entry.pid, signum)
                except ProcessLookupError:
                    continue
                except OSError as exc:
                    if on_signal_error is not None:
                        on_signal_error(entry, signum, exc)
        deadline = time.monotonic() + max(0.1, wait_s)
        while remaining and time.monotonic() < deadline:
            time.sleep(poll_interval_s)
            rows_now = read_fn([entry.pid for entry in remaining])
            if rows_now is None:
                return []
            remaining = [
                entry
                for entry in remaining
                if (row := rows_now.get(entry.pid)) is not None and matches(entry, row)
            ]
    return remaining
