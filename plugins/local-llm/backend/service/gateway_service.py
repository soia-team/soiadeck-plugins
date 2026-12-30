"""Keep one gateway running, and describe it to pages, the command line and the host."""

from __future__ import annotations

import http.client
import json
import logging
import shlex
import threading
import time

from ..adapters.gateway_credential import CredentialUnavailableError, GatewayCredential
from ..adapters.process_ledger import (
    ROLE_GATEWAY,
    LedgerDamagedError,
    OwnedProcess,
    ProcessLedger,
    ProcessTableError,
)
from ..errors import ApiError
from ..gateway.server import EFFORTS
from ..host.commands import TCP, port_pids, read_listening_ports
from ..host.gateway_process import GatewayProcess, PortTakenError, bind
from ..host.model_upstream import ModelUpstream
from ..messages import say
from ..redaction import redact
from ..runtime_context import RuntimeContext
from .operations import OperationFailed, Task

_LOG = logging.getLogger("local_llm.gateway.service")
_PORT_CHOICES = 10
_READY_WAIT_S = 10.0
_RELEASE_WAIT_S = 5.0
_PREVIOUS_WAIT_S = 1.5
_HEALTH_TIMEOUT_S = 10.0
_HEALTH_LSOF_TIMEOUT_S = 15.0
_HEALTH_LSOF_RETRIES = 1
_HEALTH_LSOF_RETRY_S = 0.2
LOG_NAME = "plugin/gateway.log"


class GatewayService:
    def __init__(
        self,
        *,
        context: RuntimeContext,
        ledger: ProcessLedger,
        credential: GatewayCredential,
        upstream: ModelUpstream,
        platform,
        generation,
    ):
        self._context = context
        self._ledger = ledger
        self._credential = credential
        self._upstream = upstream
        self._platform = platform
        self._generation = generation
        self._lock = threading.RLock()
        self._current: GatewayProcess | None = None
        self._finishing: list[GatewayProcess] = []
        self._occupied: dict | None = None
        self._epoch = 0
        self._starting_event: threading.Event | None = None

    # process

    def _running_locked(self) -> GatewayProcess | None:
        process = self._current
        return process if process is not None and process.alive else None

    def _running(self) -> GatewayProcess | None:
        with self._lock:
            return self._running_locked()

    def _occupied_snapshot(self) -> dict | None:
        with self._lock:
            return dict(self._occupied) if self._occupied is not None else None

    def access(self) -> tuple[int, str] | None:
        """Port and token for the plugin's own requests, or None while there is no gateway."""
        process = self._running()
        if process is None:
            return None
        try:
            return process.port, self._credential.read()
        except CredentialUnavailableError:
            return None

    def port(self) -> int | None:
        process = self._running()
        return process.port if process is not None else self._context.gateway_port

    def autostart(self) -> None:
        """Open the port when this process becomes active; without it everything else still works."""
        try:
            self._start()
        except (OperationFailed, CredentialUnavailableError, OSError, LedgerDamagedError, ProcessTableError) as exc:
            code = exc.code if isinstance(exc, OperationFailed) else type(exc).__name__
            _LOG.error("gateway did not start: %s", code)

    def _start(self) -> GatewayProcess:
        # Run port probes, health checks, and process spawn outside self._lock with epoch protection.
        while True:
            with self._lock:
                running = self._running_locked()
                if running is not None:
                    return running
                wait_ev = self._starting_event
                if wait_ev is None:
                    wanted = self._context.gateway_port
                    if wanted is None:
                        raise OperationFailed("provider.gateway.port_unknown")
                    start_ev = threading.Event()
                    self._starting_event = start_ev
                    start_epoch = self._epoch
                    break
            wait_ev.wait()

        listener = None
        process: GatewayProcess | None = None
        try:
            self._credential.ensure()
            listener, occupied = self._listen(wanted)
            with self._lock:
                if self._epoch != start_epoch:
                    raise OperationFailed("provider.gateway.start_failed", detail="cancelled")
            try:
                process = GatewayProcess(self._ledger, listener, self._platform.handover())
            finally:
                listener.close()
                listener = None
            with self._lock:
                if self._epoch == start_epoch and self._running_locked() is None:
                    self._current = process
                    self._occupied = occupied
                    _LOG.info("gateway started: port=%d pid=%d", process.port, process.pid)
                    committed = process
                    process = None
                    return committed
            raise OperationFailed("provider.gateway.start_failed", detail="cancelled")
        finally:
            if listener is not None:
                listener.close()
            if process is not None:
                process.end()
            with self._lock:
                if self._starting_event is start_ev:
                    self._starting_event = None
                start_ev.set()

    def _listen(self, wanted: int):
        """Take the configured port, or the next free one when someone else holds it."""
        with self._lock:
            self._occupied = None
        try:
            return bind(wanted), None
        except PortTakenError:
            pass
        if self._clear_previous(wanted):
            try:
                return bind(wanted), None
            except PortTakenError:
                pass
        occupied = {"port": wanted, "pids": TCP.read(force=True)["listen"].get(str(wanted), [])}
        with self._lock:
            self._occupied = occupied
        _LOG.warning("gateway port is taken by another program: port=%d pids=%s", wanted, occupied["pids"])
        avoid = set(self._context.protected_ports) | {target.port for target in self._upstream.targets()}
        for port in [item for item in range(wanted + 1, min(wanted + 40, 65536)) if item not in avoid][:_PORT_CHOICES]:
            try:
                return bind(port), occupied
            except PortTakenError:
                continue
        raise OperationFailed("provider.gateway.port_occupied", port=wanted, pids=occupied["pids"])

    def _clear_previous(self, port: int) -> bool:
        """End a gateway of ours that was left on the port.

        It has to be in the ledger with everything about its process confirmed, be the only one
        listening on the port, and answer with the fingerprints of this very token and data
        directory. Otherwise it is left alone and reported.
        """
        if self._recorded(port) is None:
            return False
        # Its plugin may just have gone, in which case it is about to leave by itself.
        deadline = time.monotonic() + _PREVIOUS_WAIT_S
        while time.monotonic() < deadline:
            time.sleep(0.1)
            entry = self._recorded(port)
            if entry is None:
                return True
        health, _error = self._ask_health(port, only_from=entry.pid)
        if not self._credential.is_ours(health):
            _LOG.warning("recorded gateway did not identify itself, left alone: port=%d pid=%s", port, entry.pid)
            return False
        _LOG.warning("ending a gateway left by an earlier process: port=%d pid=%s", port, entry.pid)
        return self._ledger.stop(entry)

    def _recorded(self, port: int) -> OwnedProcess | None:
        entries = self._ledger.verified()
        return next((item for item in entries if item.role == ROLE_GATEWAY and item.port == port), None)

    def release(self) -> None:
        """Give up the port; answers on their way go on until the host ends this process."""
        with self._lock:
            self._epoch += 1
            process, self._current = self._running_locked(), None
        if process is None:
            return
        if process.release(wait_s=_RELEASE_WAIT_S):
            with self._lock:
                self._finishing.append(process)
        else:
            _LOG.warning("gateway did not release its port and is ended: pid=%d", process.pid)
            process.end()

    def streams(self) -> int:
        with self._lock:
            self._finishing = [item for item in self._finishing if item.alive]
            active = (*self._finishing, *filter(None, [self._running_locked()]))
        return sum(item.streams for item in active)

    def context_changed(self, document: dict) -> None:
        process = self._running()
        if process is not None:
            process.push_context(document)

    def close(self) -> bool:
        with self._lock:
            self._epoch += 1
            process, self._current = self._running_locked(), None
        return process.end() if process is not None else True

    # commands

    def check(self, expected: str) -> None:
        actual = self.state(probe=False)["runtime_generation"]
        if actual != expected:
            raise ApiError(
                "conflict.runtime_generation", "The gateway's process has changed", current_runtime_generation=actual
            )

    def start(self, _task: Task) -> dict:
        already = self._running() is not None
        return self._started("start", already)

    def restart(self, _task: Task) -> dict:
        self._stop_or_fail("restart")
        return self._started("restart", False)

    def stop(self, _task: Task) -> dict:
        already = self._running() is None
        self._stop_or_fail("stop")
        return self._outcome("stop", "already_stopped" if already else None)

    def _stop_or_fail(self, action: str) -> None:
        if not self.close():
            raise OperationFailed("provider.gateway.stop_failed", result={"ok": False, "action": action, **self.state()})

    def _started(self, action: str, already: bool) -> dict:
        try:
            process = self._start()
        except OperationFailed as exc:
            exc.result = {"ok": False, "action": action, **self.state()}
            raise
        except (CredentialUnavailableError, OSError, LedgerDamagedError, ProcessTableError) as exc:
            raise OperationFailed(
                "provider.gateway.start_failed",
                result={"ok": False, "action": action, **self.state()},
                detail=type(exc).__name__,
            ) from exc
        deadline = time.monotonic() + _READY_WAIT_S
        while not process.ready.wait(0.05):
            if process.ended.is_set() or time.monotonic() > deadline:
                raise OperationFailed(
                    "provider.gateway.start_failed",
                    result={"ok": False, "action": action, **self.state()},
                    detail="ended" if process.ended.is_set() else "not_ready",
                )
        if already:
            return self._outcome(action, "already_running")
        moved = self._occupied_snapshot()
        if moved is not None:
            return self._outcome(action, "gateway_port_changed", wanted=moved["port"], port=process.port)
        return self._outcome(action, None)

    def _outcome(self, action: str, note: str | None, **args) -> dict:
        return {"ok": True, "action": action, **say("note", note, **args), **self.state()}

    # description

    def _ask_health(self, port: int, *, only_from: int | None = None) -> tuple[dict | None, str | None]:
        """Ask with the token; *only_from* names the one process that may be given it."""
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=_HEALTH_TIMEOUT_S)
        try:
            if only_from is not None:
                # Connected first, so the port cannot change hands between the check and the request.
                connection.connect()
                snap = None
                for attempt in range(_HEALTH_LSOF_RETRIES + 1):
                    snap = read_listening_ports(timeout=_HEALTH_LSOF_TIMEOUT_S)
                    if not snap["error"]:
                        break
                    if attempt < _HEALTH_LSOF_RETRIES:
                        time.sleep(_HEALTH_LSOF_RETRY_S)
                if snap is None or snap["error"] or port_pids(port, snap) != [only_from]:
                    return None, "listener_not_confirmed"
            headers = {"Authorization": f"Bearer {self._credential.read()}"}
            connection.request("GET", "/health", headers=headers)
            reply = connection.getresponse()
            document = json.loads(reply.read(1 << 20))
        except CredentialUnavailableError:
            return None, "credentials_unavailable"
        except (OSError, ValueError, http.client.HTTPException) as exc:
            return None, type(exc).__name__
        finally:
            connection.close()
        if reply.status != 200 or not isinstance(document, dict):
            return None, f"http_{reply.status}"
        return document, None

    def state(self, *, probe: bool = True, health: tuple[dict | None, str | None] | None = None) -> dict:
        process = self._running()
        found, error = health or (self._ask_health(process.port) if process is not None and probe else (None, None))
        started_at = process.record.started_at if process is not None else None
        return {
            "port": self.port(),
            "wanted_port": self._context.gateway_port,
            "occupied_by": self._occupied_snapshot(),
            "pid": process.pid if process is not None else None,
            "running": process is not None,
            "healthy": found is not None if process is not None else None,
            "compatible": self._credential.is_ours(found),
            "health_error": error,
            "runtime_generation": self._generation.model_generation(
                "gateway", {"pid": process.pid, "started_at": started_at} if process is not None else None
            ),
            "started_at": started_at,
            # The gateway is part of this plugin version and ends with it, so it is never out of date.
            "stale": False,
            **say("stale_note", None),
            "log": LOG_NAME,
        }

    def info(self) -> dict:
        process = self._running()
        health = self._ask_health(process.port) if process is not None else (None, None)
        state = self.state(health=health)
        document = health[0] or {}
        code = None if health[0] else "model_probe_failed" if process is not None else "router_stopped"
        return {
            **state,
            "endpoint": self._endpoint(state["port"]),
            "upstreams": {
                "scan_ports": document.get("scan_ports") or [],
                "alive": document.get("alive") or {},
                "model_count": document.get("model_count"),
                **say("error", code),
            },
            "bindings": self.bindings(state, document),
        }

    def _endpoint(self, port: int | None) -> dict:
        root = f"http://127.0.0.1:{port}"
        shown = redact(self._credential.path)
        # The tilde form only works in a shell while it needs no quotes.
        file = shown if shown == shlex.quote(shown).replace("'", "") and " " not in shown else shlex.quote(str(self._credential.path))
        return {
            "base_url": f"{root}/v1",
            "models_url": f"{root}/v1/models",
            "health_url": f"{root}/health",
            "health_curl": f'curl -H "Authorization: Bearer $(cat {file})" {root}/health',
            "curl": f"curl {root}/v1/models",
            "token_file": shown,
            **say("api_key_note", "gateway_token_file"),
            "effort_levels": sorted(EFFORTS),
        }

    def bindings(self, state: dict | None = None, health: dict | None = None) -> dict:
        if state is None:
            process = self._running()
            answer = self._ask_health(process.port) if process is not None else (None, None)
            state, health = self.state(health=answer), answer[0]
        alive = {port: set(names) for port, names in ((health or {}).get("alive") or {}).items()}
        snap = TCP.read()
        rows = []
        for target in sorted(self._upstream.targets(), key=lambda item: item.config):
            listening = bool(snap["listen"].get(str(target.port)))
            bound = target.wire in alive.get(str(target.port), ())
            reason = None
            if not state["running"]:
                reason = "router_stopped"
            elif not listening:
                reason = "model_stopped"
            elif not bound:
                reason = "model_unrecognized"
            rows.append(
                {
                    "config": target.config,
                    "model": target.path,
                    "port": target.port,
                    "running": listening,
                    "in_scan": True,
                    "bound": reason is None,
                    **say("reason", reason),
                }
            )
        return {
            "rows": rows,
            "bound_count": sum(row["bound"] for row in rows),
            "scan_ports": (health or {}).get("scan_ports") or [],
            "scan_source": (health or {}).get("scan_source"),
            "router_running": state["running"],
            "error": state["health_error"],
        }
