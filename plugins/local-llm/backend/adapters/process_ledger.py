"""The list of processes this plugin started, kept so they can be told apart from everyone else's.

The host reads the same file to stop models when the plugin cannot, so the layout is fixed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import signal
import stat
import threading
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from ..host.commands import run_rc
from ..host.processes import start_epoch
from .write_gate import WriteGate

_LOG = logging.getLogger("local_llm.ledger")

SCHEMA = "soiadeck.plugin-owned-processes/1"
ROLE_MODEL = "model"
ROLE_GATEWAY = "gateway"
_ROLES = frozenset({ROLE_MODEL, ROLE_GATEWAY})
_PS_TIMEOUT_S = 15.0
_START_TOLERANCE_S = 1
_KEEP_DAMAGED = 3
_MAX_BYTES = 256 * 1024
_MAX_ENTRIES = 128
_TERM_WAIT_S = 20.0
_KILL_WAIT_S = 5.0
_COMPLETE_RETRIES = 1
_COMPLETE_RETRY_WAIT_S = 0.2


class LedgerDamagedError(RuntimeError):
    """The file exists but cannot be trusted; nothing is known about running models."""


class StillRunningError(RuntimeError):
    """A process recorded under this name is alive; replacing its record would orphan it."""


class ProcessTableError(RuntimeError):
    """The process list could not be read, so no ownership can be confirmed."""


@dataclass(frozen=True)
class OwnedProcess:
    name: str
    role: str
    port: int
    recorded_at: int
    argv_tail_sha256: str
    argv_tail_length: int
    pid: int | None = None
    started_at: int | None = None


def argument_tail(argv: list[str]) -> bytes:
    """What ``ps`` shows after the program, whichever interpreter a script runs under."""
    return " ".join(argv[1:]).encode("utf-8", "surrogateescape")


def _is_int(value: object) -> bool:
    return type(value) is int and value > 0


def _parse(raw: object) -> OwnedProcess | None:
    if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or raw.get("role") not in _ROLES:
        return None
    digest = raw.get("argv_tail_sha256")
    if not isinstance(digest, str) or not all(_is_int(raw.get(k)) for k in ("port", "recorded_at", "argv_tail_length")):
        return None
    if any(raw.get(k) is not None and not _is_int(raw.get(k)) for k in ("pid", "started_at")):
        return None
    return OwnedProcess(**{field: raw.get(field) for field in OwnedProcess.__dataclass_fields__})


def _process_table(pids: Iterable[int]) -> dict[int, tuple[int, int, bool, int | None]]:
    """Return uid, process group, whether it is a zombie, and start time for each live pid."""
    wanted = ",".join(str(pid) for pid in sorted(set(pids)))
    if not wanted:
        return {}
    code, out = run_rc(["ps", "-ww", "-o", "pid=,uid=,pgid=,stat=,lstart=", "-p", wanted], timeout=_PS_TIMEOUT_S)
    if code not in (0, 1) or "<error" in out or (code == 1 and out):
        raise ProcessTableError("ps failed")
    table = {}
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) == 5 and all(part.isdigit() for part in parts[:3]):
            table[int(parts[0])] = (int(parts[1]), int(parts[2]), parts[3].startswith("Z"), start_epoch(parts[4]))
    return table


def alive(pid: int | None) -> bool:
    """A cheap check without a child process; it does not prove whose process it is."""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def process_group(pid: int) -> int:
    """The leader of a pid's group, which for our launches is the recorded process."""
    try:
        return os.getpgid(pid)
    except OSError:
        return -1


class ProcessLedger:
    """Reads, rewrites and verifies the ledger; every signal goes through :meth:`stop`."""

    def __init__(self, path: Path, gate: WriteGate):
        self._path = path
        self._gate = gate
        self._lock = threading.RLock()

    def read(self) -> list[OwnedProcess]:
        entries, complete = self._read()
        if not complete:
            raise LedgerDamagedError("the process ledger cannot be read")
        return entries

    def _read(self) -> tuple[list[OwnedProcess], bool]:
        """Return the entries and whether the file is sound.

        A file that others could have written is not believed at all, as the host does.
        """
        try:
            fd = os.open(self._path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return [], True
        except OSError:
            return [], False
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(fd)
            private = stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077 and info.st_uid == os.getuid()
            if not private or info.st_size > _MAX_BYTES:
                return [], False
            try:
                document = json.loads(handle.read(_MAX_BYTES + 1))
            except (OSError, ValueError):
                return [], False
        rows = document.get("processes") if isinstance(document, dict) else None
        if not isinstance(rows, list) or len(rows) > _MAX_ENTRIES or document.get("schema") != SCHEMA:
            return [], False
        entries = [entry for row in rows if (entry := _parse(row)) is not None]
        return entries, len(entries) == len(rows)

    def _write(self, entries: list[OwnedProcess]) -> None:
        rows = [{key: value for key, value in asdict(entry).items() if value is not None} for entry in entries]
        staged = self._path.with_name(f".{self._path.name}.{os.getpid()}")
        with self._gate.writing():
            fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"schema": SCHEMA, "processes": rows}, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(staged, self._path)

    def begin(self, name: str, role: str, port: int, argv: list[str]) -> OwnedProcess:
        """Record a launch before it happens, so a crash in between leaves a trace."""
        tail = argument_tail(argv)
        entry = OwnedProcess(name, role, port, int(time.time()), hashlib.sha256(tail).hexdigest(), len(tail))
        with self._lock:
            entries = self.read()
            if self._verify([row for row in entries if (row.name, row.role) == (name, role)]):
                raise StillRunningError(name)
            self._write([row for row in entries if (row.name, row.role) != (name, role)] + [entry])
        return entry

    def complete(self, entry: OwnedProcess, pid: int) -> OwnedProcess:
        started_at: int | None = None
        for attempt in range(_COMPLETE_RETRIES + 1):
            try:
                started_at = _process_table([pid]).get(pid, (0, 0, False, None))[3]
                break
            except ProcessTableError:
                if attempt < _COMPLETE_RETRIES:
                    time.sleep(_COMPLETE_RETRY_WAIT_S)
        # Never fabricate started_at from recorded_at when ps cannot confirm it.
        done = OwnedProcess(**{**asdict(entry), "pid": pid, "started_at": started_at})
        self._replace(entry, done)
        return done

    def discard(self, entry: OwnedProcess) -> None:
        self._replace(entry, None)

    def _replace(self, old: OwnedProcess, new: OwnedProcess | None) -> None:
        with self._lock:
            kept = [row for row in self.read() if row != old]
            self._write(kept + ([new] if new is not None else []))

    def verified(self) -> list[OwnedProcess]:
        """Entries whose process is alive and is provably the one that was recorded."""
        return self._verify(self.read())

    @staticmethod
    def _classify(entries: list[OwnedProcess]) -> tuple[list[OwnedProcess], list[OwnedProcess]]:
        """Split entries into (confirmed, unclear_live), dropping only confirmed-gone rows."""
        table = _process_table(entry.pid for entry in entries if entry.pid)
        confirmed: list[OwnedProcess] = []
        unclear_live: list[OwnedProcess] = []
        for entry in entries:
            if not entry.pid:
                continue
            row = table.get(entry.pid)
            if row is None:
                continue
            uid, group, zombie, started_at = row
            if zombie:
                continue
            if (
                uid == os.getuid()
                and group == entry.pid
                and started_at is not None
                and entry.started_at is not None
                and abs(started_at - entry.started_at) <= _START_TOLERANCE_S
            ):
                confirmed.append(entry)
            elif alive(entry.pid):
                unclear_live.append(entry)
        return confirmed, unclear_live

    @classmethod
    def _verify(cls, entries: list[OwnedProcess]) -> list[OwnedProcess]:
        return cls._classify(entries)[0]

    def running_names(self, role: str) -> list[str]:
        """Names with a live pid, for the health report; it must not start any command."""
        return sorted({entry.name for entry in self._read()[0] if entry.role == role and alive(entry.pid)})

    def stop(self, entry: OwnedProcess) -> bool:
        """End one process group, checking again before each signal; False if it is still there."""
        for signum, wait_s in ((signal.SIGTERM, _TERM_WAIT_S), (signal.SIGKILL, _KILL_WAIT_S)):
            confirmed, unclear_live = self._classify([entry])
            if not confirmed:
                if unclear_live:
                    _LOG.warning(
                        "process identity unconfirmed, leaving untouched: name=%s pid=%s", entry.name, entry.pid
                    )
                    return False
                break
            try:
                os.killpg(int(entry.pid or 0), signum)
            except ProcessLookupError:
                break
            except OSError as exc:
                _LOG.warning("signal failed: name=%s pid=%s error=%s", entry.name, entry.pid, type(exc).__name__)
                return False
            deadline = time.monotonic() + wait_s
            while time.monotonic() < deadline:
                confirmed, unclear_live = self._classify([entry])
                if not confirmed:
                    if unclear_live:
                        return False
                    break
                time.sleep(0.2)
        confirmed, unclear_live = self._classify([entry])
        if confirmed or unclear_live:
            return False
        self.discard(entry)
        return True

    def tidy(self) -> None:
        """Drop only entries confirmed gone; keep unconfirmed live entries for later checks."""
        with self._lock:
            entries = self.read()
            confirmed, unclear_live = self._classify(entries)
            keep_ids = {id(item) for item in confirmed} | {id(item) for item in unclear_live}
            kept = [entry for entry in entries if id(entry) in keep_ids]
            if kept != entries:
                self._write(kept)

    def repair(self) -> bool:
        """Rebuild a damaged ledger from what can still be confirmed, keeping the old file.

        A process that cannot be confirmed is not adopted; it shows up as one the plugin
        did not start, and nothing ever signals it.
        """
        with self._lock:
            entries, complete = self._read()
            if complete:
                return False
            try:
                salvaged = self._verify(entries)
            except ProcessTableError:
                salvaged = []
            saved = self._path.with_name(f"{self._path.name}.damaged-{time.time_ns()}")
            with self._gate.writing():
                try:
                    shutil.copyfile(self._path, saved)
                    saved.chmod(0o600)
                except OSError:
                    os.replace(self._path, saved)
            self._write(salvaged)
            older = sorted(self._path.parent.glob(f"{self._path.name}.damaged-*"))[:-_KEEP_DAMAGED]
            for path in older:
                path.unlink(missing_ok=True)
        _LOG.warning("process ledger was damaged and rebuilt: kept=%d saved_as=%s", len(salvaged), saved.name)
        return True
