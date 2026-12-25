"""Send a request to a configured model, and to nothing else.

An inference server loads whatever model a request names, so a name is only accepted when
it belongs to a launch configuration, is replaced by that configuration's own model, and is
sent only while the process on its port is the one serving that model.
"""

from __future__ import annotations

import ctypes
import http.client
import json
import logging
import os
import re
import socket
import struct
import sys
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass

from ..adapters.serve_trust_guard import ServeTrustGuardAdapter
from .commands import TCP, read_listening_ports, run_rc
from .processes import start_epoch
from .runtime_lock import RuntimeLock
from .serve_config import ServeConfigAdapter, model_key

_LOG = logging.getLogger("local_llm.upstream")
_CONNECT_TIMEOUT_S = 5.0
_LSOF_TIMEOUT_S = 20.0
_PS_TIMEOUT_S = 15.0
_IDENTITY_TTL_S = 10.0
_UNREADABLE_RETRIES = 1
_RETRY_BACKOFF_S = 0.2
_LEDGER_NAME = "owned-processes.json"
_PROC_PIDLISTFDS = 1
_PROC_PIDFDSOCKETINFO = 3
_PROX_FDTYPE_SOCKET = 2
_SOCKINFO_TCP = 2
_TSI_S_LISTEN = 1
_AF_INET = 2
_AF_INET6 = 30
_FDINFO_SIZE = 8
_SOCKINFO_SIZE = 792
_MAX_FD_BUFFER_BYTES = 4 * 1024 * 1024
_LIBPROC_LOCK = threading.Lock()
_LIBPROC_LOADED = False
_LIBPROC = None
# Request fields that make an inference server load something besides its model.
_LOADING_FIELDS = ("draft_model", "adapters", "adapter", "adapter_path", "model_path")
_MODULE = re.compile(r"^\S*python[\d.]*(?:\s+-[A-Za-z]+)*?\s+-m\s+\S+", re.IGNORECASE)
_MODEL_OPTION = re.compile(r"(?:^|\s)(?:--mo(?:d(?:e(?:l)?)?)?|-m)(?:=|\s+)")


class RequestNotAllowedError(ValueError):
    """The request asks the server to load something else."""

    def __init__(self, field: str):
        super().__init__(field)
        self.field = field


class ModelNotRunningError(RuntimeError):
    """Nothing on the port is known to serve this model."""


class ModelNotAllowedError(RuntimeError):
    """The model would run code of its own that has not been confirmed."""

    def __init__(self, refusal: dict):
        super().__init__(refusal["code"])
        self.refusal = refusal


class RuntimeUnreadableError(RuntimeError):
    """Listening ports or processes cannot be read, so nothing can be confirmed."""


@dataclass(frozen=True)
class Target:
    config: str
    port: int
    path: str
    wire: str
    engine: str | None

    @property
    def names(self) -> set[str]:
        return {self.config, self.path, self.wire, model_key(self.path) or self.config}


def serves(command: str, target: Target) -> bool:
    """Whether a process's command line names exactly this configuration's model."""
    if target.engine == "omlx":
        # It serves one directory and only accepts the names it finds there.
        return "omlx" in command
    text = _MODULE.sub("", command)
    starts = [match.end() for match in _MODEL_OPTION.finditer(text)]
    if not starts and " serve " in text:
        starts = [text.index(" serve ") + len(" serve ")]
    return bool(starts) and all(_names(text[start:].lstrip(), target.path) for start in starts)


def _names(rest: str, path: str) -> bool:
    # A longer name that merely begins with this path must not pass, hence the option that follows.
    if any(rest == value or rest.startswith(f"{value} -") for value in (path, path + "/")):
        return True
    first = rest.split(None, 1)[0] if rest else ""
    after = rest[len(first) :].lstrip()
    return first.startswith("/") and (not after or after.startswith("-")) and os.path.realpath(first) == os.path.realpath(path)


class _IdentityEntry:
    __slots__ = ("holders", "ledger_sig", "verified_at")

    def __init__(self, holders: tuple[tuple[int, int, int | None], ...], verified_at: float, ledger_sig: tuple[int, int, int] | None):
        self.holders = holders
        self.verified_at = verified_at
        self.ledger_sig = ledger_sig


def _pid_live_in_group(pid: int, pgid: int) -> bool:
    try:
        os.kill(pid, 0)
        return os.getpgid(pid) == pgid
    except OSError:
        return False


def _load_libproc():
    global _LIBPROC_LOADED, _LIBPROC
    if _LIBPROC_LOADED:
        return _LIBPROC
    with _LIBPROC_LOCK:
        if _LIBPROC_LOADED:
            return _LIBPROC
        if sys.platform == "darwin":
            try:
                lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
                lib.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
                lib.proc_pidinfo.restype = ctypes.c_int
                lib.proc_pidfdinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
                lib.proc_pidfdinfo.restype = ctypes.c_int
                _LIBPROC = lib
            except OSError:
                _LIBPROC = None
        _LIBPROC_LOADED = True
        return _LIBPROC


def _pid_listening_on_port(pid: int, port: int) -> bool:
    """Confirm without subprocesses that pid still owns a TCP LISTEN socket on port; fail closed."""
    lib = _load_libproc()
    if lib is None or pid <= 0 or not (0 < port < 65536):
        return False
    try:
        needed = lib.proc_pidinfo(pid, _PROC_PIDLISTFDS, 0, None, 0)
        if needed <= 0:
            return False
        buf_size = min(needed + 64 * _FDINFO_SIZE, _MAX_FD_BUFFER_BYTES)
        buf = ctypes.create_string_buffer(buf_size)
        actual = lib.proc_pidinfo(pid, _PROC_PIDLISTFDS, 0, buf, buf_size)
        if actual <= 0:
            return False
        sbuf = ctypes.create_string_buffer(_SOCKINFO_SIZE)
        raw = buf.raw[:actual]
        for off in range(0, len(raw) - _FDINFO_SIZE + 1, _FDINFO_SIZE):
            fd, fdtype = struct.unpack_from("=iI", raw, off)
            if fdtype != _PROX_FDTYPE_SOCKET:
                continue
            if lib.proc_pidfdinfo(pid, fd, _PROC_PIDFDSOCKETINFO, sbuf, _SOCKINFO_SIZE) != _SOCKINFO_SIZE:
                continue
            sraw = sbuf.raw
            family = struct.unpack_from("=i", sraw, 184)[0]
            kind = struct.unpack_from("=i", sraw, 256)[0]
            lport_raw = struct.unpack_from("=i", sraw, 268)[0]
            state = struct.unpack_from("=i", sraw, 344)[0]
            if family in (_AF_INET, _AF_INET6) and kind == _SOCKINFO_TCP and state == _TSI_S_LISTEN:
                if socket.ntohs(lport_raw & 0xFFFF) == port:
                    return True
    except (OSError, ValueError, struct.error, ctypes.ArgumentError):
        return False
    return False


def _read_process_table(pids: list[int]) -> dict[int, tuple[int, int | None, str]]:
    """Return pid -> (pgid, started_at, command) or raise RuntimeUnreadableError."""
    code, out = run_rc(
        ["ps", "-ww", "-o", "pid=,pgid=,lstart=,command=", "-p", ",".join(map(str, pids))],
        timeout=_PS_TIMEOUT_S,
    )
    if "<error" in out or code not in (0, 1) or (code == 1 and out):
        raise RuntimeUnreadableError("processes")
    table: dict[int, tuple[int, int | None, str]] = {}
    for line in out.splitlines():
        parts = line.split(None, 7)
        if len(parts) == 8 and parts[0].isdigit() and parts[1].isdigit():
            lstart = " ".join(parts[2:7])
            table[int(parts[0])] = (int(parts[1]), start_epoch(lstart), parts[7])
    return table


class ModelUpstream:
    def __init__(self, serve: ServeConfigAdapter, lock: RuntimeLock, guard: ServeTrustGuardAdapter):
        self._serve = serve
        self._lock = lock
        self._guard = guard
        self._ledger_path = lock.data_dir / _LEDGER_NAME
        self._cache_lock = threading.Lock()
        self._cache: dict[tuple[str, int, str, str | None], _IdentityEntry] = {}
        self._probe_locks: dict[tuple[str, int, str, str | None], threading.Lock] = {}

    @staticmethod
    def _cache_key(target: Target) -> tuple[str, int, str, str | None]:
        return (target.config, target.port, target.path, target.engine)

    def _ledger_signature(self) -> tuple[int, int, int] | None:
        try:
            info = os.stat(self._ledger_path)
            return (info.st_ino, info.st_mtime_ns, info.st_size)
        except OSError:
            return None

    def _probe_lock(self, key: tuple[str, int, str, str | None]) -> threading.Lock:
        with self._cache_lock:
            lock = self._probe_locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._probe_locks[key] = lock
            return lock

    def _cached_valid(self, key: tuple[str, int, str, str | None], ledger_sig: tuple[int, int, int] | None) -> bool:
        with self._cache_lock:
            entry = self._cache.get(key)
        if entry is None:
            return False
        if time.monotonic() - entry.verified_at >= _IDENTITY_TTL_S or entry.ledger_sig != ledger_sig:
            self._invalidate_key(key)
            return False
        if not entry.holders or not all(
            _pid_live_in_group(pid, pgid) and _pid_listening_on_port(pid, key[1])
            for pid, pgid, _started in entry.holders
        ):
            self._invalidate_key(key)
            return False
        return True

    def _invalidate_key(self, key: tuple[str, int, str, str | None]) -> None:
        with self._cache_lock:
            self._cache.pop(key, None)

    def invalidate(self, target: Target) -> None:
        """Drop cached identity for a target so the next check probes again."""
        self._invalidate_key(self._cache_key(target))

    def targets(self) -> list[Target]:
        found = []
        for config, spec in self._serve.specs().items():
            port, path = spec.get("port"), spec.get("model")
            if type(port) is int and 0 < port < 65536 and path:
                found.append(Target(config, port, path, spec.get("model_id") or path, spec.get("engine")))
        return found

    def resolve(self, name: object) -> Target | None:
        """Only an exact, unambiguous name of a configuration counts."""
        if not isinstance(name, str) or not name:
            return None
        matches = [target for target in self.targets() if name in target.names]
        exact = [target for target in matches if target.config == name]
        chosen = exact or matches
        return chosen[0] if len(chosen) == 1 else None

    def _verified_holders(
        self, targets: Iterable[Target], *, force: bool, listen_only: bool = False
    ) -> dict[Target, tuple[tuple[int, int, int | None], ...]]:
        """Map each verified target to its listening (pid, pgid, started_at) tuples."""
        snap = read_listening_ports(timeout=_LSOF_TIMEOUT_S) if listen_only else TCP.read(force=force)
        if snap["error"]:
            raise RuntimeUnreadableError("ports")
        holders = {target: snap["listen"].get(str(target.port), []) for target in targets}
        pids = sorted({pid for held in holders.values() for pid in held})
        if not pids:
            return {}
        table = _read_process_table(pids)
        verified: dict[Target, tuple[tuple[int, int, int | None], ...]] = {}
        for target, held in holders.items():
            groups = {table[pid][0] for pid in held if pid in table and serves(table[pid][2], target)}
            if held and groups and all(pid in table and table[pid][0] in groups for pid in held):
                verified[target] = tuple((pid, table[pid][0], table[pid][1]) for pid in held)
        return verified

    def running(self, targets: Iterable[Target], *, force: bool = True) -> list[Target]:
        """The targets whose port is held by a process that serves them, and by nothing else."""
        return list(self._verified_holders(targets, force=force))

    def _check_identity(self, target: Target, *, force: bool = False) -> None:
        key = self._cache_key(target)
        ledger_sig = self._ledger_signature()
        if not force and self._cached_valid(key, ledger_sig):
            return
        with self._probe_lock(key):
            # Re-check after waiting so concurrent requests share one probe.
            ledger_sig = self._ledger_signature()
            if not force and self._cached_valid(key, ledger_sig):
                return
            verified = self._verified_holders([target], force=True, listen_only=True)
            holders = verified.get(target)
            if not holders:
                self._invalidate_key(key)
                raise ModelNotRunningError(target.config)
            with self._cache_lock:
                self._cache[key] = _IdentityEntry(holders, time.monotonic(), ledger_sig)

    def check(self, target: Target, *, force: bool = False) -> None:
        """Raise unless this model may be loaded and is what its port serves right now."""
        # A shared engine loads a model when it is asked for, so asking is the same as starting it.
        refusal = self._guard.verify_model(target.path)
        if refusal is not None:
            raise ModelNotAllowedError(refusal)
        for attempt in range(_UNREADABLE_RETRIES + 1):
            try:
                self._check_identity(target, force=force)
                return
            except RuntimeUnreadableError:
                if attempt >= _UNREADABLE_RETRIES:
                    raise
                _LOG.info("retrying unreadable model identity check: config=%s attempt=%d", target.config, attempt + 1)
                time.sleep(_RETRY_BACKOFF_S)

    @staticmethod
    def pinned(payload: dict, target: Target) -> dict:
        """The same request, asking for the configuration's own model and loading nothing else."""
        for field in _LOADING_FIELDS:
            if payload.get(field) is not None:
                raise RequestNotAllowedError(field)
        return {**payload, "model": target.wire}

    def send(self, target: Target, path: str, payload: dict, *, timeout_s: float) -> http.client.HTTPResponse:
        """Check the process once more and hand it the request before anything may replace it."""
        body = json.dumps(self.pinned(payload, target)).encode()
        connection = http.client.HTTPConnection("127.0.0.1", target.port, timeout=_CONNECT_TIMEOUT_S)
        try:
            with self._lock.sending():
                self.check(target)
                connection.connect()
                connection.sock.settimeout(timeout_s)
                connection.request("POST", path, body=body, headers={"Content-Type": "application/json"})
            response = connection.getresponse()
        except (OSError, http.client.HTTPException):
            self.invalidate(target)
            connection.close()
            raise
        except BaseException:
            connection.close()
            raise
        return _Owned.attach(response, connection)


class _Owned:
    """Closing an answer also closes the connection it came over."""

    @staticmethod
    def attach(response: http.client.HTTPResponse, connection: http.client.HTTPConnection) -> http.client.HTTPResponse:
        close = response.close

        def close_both() -> None:
            try:
                close()
            finally:
                connection.close()

        response.close = close_both  # type: ignore[method-assign]
        return response
