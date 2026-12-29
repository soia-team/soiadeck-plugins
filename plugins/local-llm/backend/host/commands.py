"""Run read-only system commands with the child environment, and look at listening ports."""

from __future__ import annotations

import subprocess
import threading
import time

from ..runtime_context import current

TCP_SNAPSHOT_TTL = 1.5


def run(cmd: list[str], timeout: float = 15) -> str:
    """Return stripped output, or an ``<error ...>`` marker when the command did not run."""
    return run_rc(cmd, timeout=timeout)[1]


def run_rc(cmd: list[str], timeout: float = 15) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=current().child_env(LC_ALL="C", LANG="C", TZ="UTC0"),
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return -1, f"<error: {type(exc).__name__}>"
    return proc.returncode, (proc.stdout + proc.stderr).strip()


class CommandRunnerAdapter:
    run = staticmethod(run)

    @staticmethod
    def run_rc(cmd, timeout=15):
        """Package managers and shells: keep the user's locale and time zone."""
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                env=current().child_env(),
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            return -1, f"<error: {type(exc).__name__}>"
        return proc.returncode, (proc.stdout + proc.stderr).strip()


def _local_port(address: str) -> str | None:
    port = address.rsplit(":", 1)[-1] if ":" in address else ""
    return port if port.isdigit() else None


def _parse_lsof(out: str) -> dict:
    listen: dict[str, list[int]] = {}
    established: dict[str, int] = {}
    pid: int | None = None
    name: str | None = None
    for line in out.splitlines():
        tag, value = line[:1], line[1:]
        if tag == "p":
            pid = int(value) if value.isdigit() else None
        elif tag == "f":
            name = None
        elif tag == "n":
            name = value
        elif tag == "T" and name:
            if value == "ST=LISTEN":
                port = _local_port(name)
                if port and pid is not None and pid not in listen.setdefault(port, []):
                    listen[port].append(pid)
            elif value == "ST=ESTABLISHED":
                port = _local_port(name.split("->")[0])
                if port:
                    established[port] = established.get(port, 0) + 1
    return {"ts": time.time(), "listen": listen, "established": established, "error": None}


def _probe_tcp(timeout: float = 20.0) -> dict:
    code, out = run_rc(["lsof", "-nP", "-iTCP", "-FpnT"], timeout=timeout)
    if code != 0 or not out or "<error" in out:
        return {"ts": time.time(), "listen": {}, "established": {}, "error": (out or "lsof returned nothing")[:200]}
    return _parse_lsof(out)


def read_listening_ports(*, timeout: float = 20.0) -> dict:
    """Query listening TCP sockets only, avoiding established-socket overhead."""
    code, out = run_rc(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-FpnT"], timeout=timeout)
    if code != 0 or not out or "<error" in out:
        return {"ts": time.time(), "listen": {}, "established": {}, "error": (out or "lsof returned nothing")[:200]}
    return _parse_lsof(out)


class _InFlightProbe:
    __slots__ = ("event", "result", "error")

    def __init__(self) -> None:
        self.event = threading.Event()
        self.result: dict | None = None
        self.error: BaseException | None = None


class TcpSnapshot:
    """Shares one recent port listing between callers; a forced read always looks again."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last: dict | None = None
        self._last_mono: float = float("-inf")
        self._in_flight: _InFlightProbe | None = None
        self._gen: int = 0

    def read(self, force: bool = False) -> dict:
        start_gen: int | None = None
        while True:
            with self._lock:
                if (
                    not force
                    and self._last is not None
                    and (time.monotonic() - self._last_mono) < TCP_SNAPSHOT_TTL
                ):
                    return dict(self._last)
                if force and start_gen is not None and self._gen > start_gen and self._last is not None:
                    return dict(self._last)
                flight = self._in_flight
                if flight is not None:
                    if force and start_gen is None:
                        start_gen = self._gen
                else:
                    flight = _InFlightProbe()
                    self._in_flight = flight
                    break
            # Coalesce concurrent cold/stale reads behind the single in-flight probe without holding self._lock.
            flight.event.wait()
            if flight.error is not None:
                raise flight.error
            if flight.result is not None:
                return dict(flight.result)
        # Run lsof outside self._lock so concurrent cached readers never stall for up to 20s.
        try:
            fresh = _probe_tcp()
            fresh_mono = time.monotonic()
        except BaseException as exc:
            with self._lock:
                flight.error = exc
                self._in_flight = None
                flight.event.set()
            raise
        with self._lock:
            if fresh_mono >= self._last_mono:
                self._last = fresh
                self._last_mono = fresh_mono
            self._gen += 1
            flight.result = fresh
            self._in_flight = None
            flight.event.set()
            return dict(self._last)


TCP = TcpSnapshot()


def port_listening(port: object, snap: dict | None = None) -> bool | None:
    """None means it could not be determined."""
    if port is None:
        return None
    snap = snap or TCP.read()
    return None if snap.get("error") else str(port) in snap["listen"]


def port_pids(port: object, snap: dict | None = None) -> list[int]:
    snap = snap or TCP.read()
    return list(snap["listen"].get(str(port), []))
