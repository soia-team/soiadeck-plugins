"""Start and stop models, touching only processes the ledger proves to be the plugin's own."""

from __future__ import annotations

import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from ..adapters.process_ledger import (
    ROLE_MODEL,
    LedgerDamagedError,
    OwnedProcess,
    ProcessLedger,
    ProcessTableError,
    process_group,
)
from ..domain.launch_command import UnsupportedCommandError, launch_argv
from ..errors import ApiError
from ..host import model_launcher
from ..host.commands import TCP
from ..runtime_context import current, expand_user
from .operations import OperationFailed, OperationHandedOver, Task

_LOG = logging.getLogger("local_llm.serving")
_NOT_OWNED, _STILL_RUNNING = "not_owned", "still_running"


def configuration(name: str) -> dict | None:
    """Read one launch configuration as it is on disk right now."""
    try:
        document = json.loads(current().models_conf.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rows = document.get("configs") if isinstance(document, dict) else None
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, dict) and row.get("config") == name and row.get("path") and type(row.get("port")) is int:
            return row
    return None


class PortUse:
    """Who listens on one port, split by whether the ledger confirms them."""

    def __init__(self, owned: list[OwnedProcess], foreign: list[int]):
        self.owned, self.foreign = owned, foreign


class ServingService:
    def __init__(self, *, ledger: ProcessLedger, catalog, generation, trust_guard):
        self._ledger = ledger
        self._catalog = catalog
        self._generation = generation
        self._trust_guard = trust_guard
        # Held while processes are being replaced, so chat never proves an identity that is changing.
        self.changing = threading.RLock()

    # what is there

    def _verified(self) -> list[OwnedProcess]:
        try:
            return self._ledger.verified()
        except LedgerDamagedError as exc:
            raise ApiError(
                "conflict.capability_unavailable", "The process ledger is damaged", reason="ledger_damaged"
            ) from exc
        except ProcessTableError as exc:
            raise ApiError(
                "conflict.capability_unavailable", "The process list cannot be read", reason="port_owner_unknown"
            ) from exc

    def port_use(self, port: int) -> PortUse:
        snap = TCP.read(force=True)
        if snap["error"]:
            raise ApiError(
                "conflict.capability_unavailable", "Listening ports cannot be read", reason="port_owner_unknown", port=port
            )
        verified = {entry.pid: entry for entry in self._verified()}
        # One that is still loading does not listen yet, but it will want this port.
        owned = {entry.pid: entry for entry in verified.values() if entry.port == port}
        foreign = []
        for pid in snap["listen"].get(str(port), []):
            entry = verified.get(process_group(pid))
            if entry is None:
                foreign.append(pid)
            else:
                owned[entry.pid] = entry
        return PortUse(list(owned.values()), foreign)

    def _row(self, rows: list[dict], config: str) -> dict:
        return next((row for row in rows if row.get("config") == config), {})

    def _expect(self, rows: list[dict], config: str, expected: str) -> None:
        actual = self._generation.model_generation(config, _process_of(self._row(rows, config)))
        if actual is None or actual != expected:
            raise ApiError(
                "conflict.runtime_generation", "The model's process has changed", current_runtime_generation=actual
            )

    @staticmethod
    def _require_acknowledged(others: list[dict], acknowledged: list[str]) -> None:
        if any(item["name"] not in acknowledged for item in others):
            raise ApiError(
                "conflict.runtime_generation",
                "Other models share this service",
                reason="shared_service",
                other_models=others,
            )

    # start

    def check_start(self, config: str, acknowledged: list[str]) -> tuple[dict, dict[str, str], list[str], PortUse, list[dict]]:
        """Refuse anything that would need to stop a process we cannot prove is ours."""
        entry = configuration(config)
        if entry is None:
            raise ApiError("request.invalid_body", "No such launch configuration", field="config", reason="unknown_config")
        extra, argv = self._arguments(entry)
        rejection = self._trust_guard.verify_start_allowed(entry, argv)
        if rejection is not None:
            raise ApiError(
                "conflict.capability_unavailable",
                rejection["error"],
                reason=rejection["code"],
                requires_reconfirmation=True,
            )
        # Resolved before anything is stopped.
        argv[0] = self._program(argv[0])
        env = model_launcher.launch_environment(extra)
        port = entry["port"]
        if port in current().protected_ports:
            raise ApiError("conflict.capability_unavailable", "This port is reserved", reason="port_occupied", port=port)
        use = self.port_use(port)
        if use.foreign:
            raise ApiError(
                "conflict.capability_unavailable",
                "Another program uses this port",
                reason="port_occupied",
                port=port,
                pids=use.foreign,
            )
        others: list[dict] = []
        if use.owned:
            service = self._row(self._catalog.live_rows(), config).get("service") or {}
            if service.get("shared") is None:
                raise ApiError(
                    "conflict.capability_unavailable",
                    "It is not known which models use this port",
                    reason="port_owner_unknown",
                    port=port,
                )
            others = service["other_models"]
            self._require_acknowledged(others, acknowledged)
        return entry, env, argv, use, others

    @staticmethod
    def _arguments(entry: dict) -> tuple[dict[str, str], list[str]]:
        try:
            return launch_argv(entry, expand_user)
        except UnsupportedCommandError as exc:
            raise ApiError(
                "conflict.capability_unavailable",
                "This edited command needs a shell",
                reason="provider.model.command_unsupported",
                detail=str(exc),
            ) from exc

    @staticmethod
    def _program(name: str) -> str:
        try:
            return model_launcher.find_program(name)
        except model_launcher.ProgramNotFoundError as exc:
            raise ApiError(
                "conflict.capability_unavailable",
                "The inference program is not installed",
                reason="provider.engine.not_installed",
                program=exc.program,
                searched=exc.searched,
            ) from exc

    def start(self, task: Task) -> dict:
        config = task.params["config"]
        with self.changing:
            entry, env, argv, use, others = self.check_start(config, task.params["acknowledged_models"])
            for occupant in use.owned:
                if not self._ledger.stop(occupant):
                    raise OperationFailed(
                        "provider.model.stop_failed",
                        result=self._result(1, [], [_left(occupant.name, occupant.port, occupant.pid, _STILL_RUNNING)]),
                        name=occupant.name,
                        pid=occupant.pid,
                    )
            task.raise_if_stopping()
            try:
                owned, _log = model_launcher.start(self._ledger, entry, argv, env)
            except OSError as exc:
                raise OperationFailed(
                    "provider.model.start_failed", result=self._result(1, _names(others)), detail=type(exc).__name__
                ) from exc
        return self._await_ready(task, entry, owned, _names(others))

    def continue_start(self, task: Task) -> dict:
        """Wait on for a model an earlier plugin process launched."""
        config = task.params["config"]
        entry = configuration(config)
        owned = next((item for item in self._ledger.verified() if item.name == config and item.role == ROLE_MODEL), None)
        if entry is None or owned is None:
            raise OperationFailed("operation.interrupted")
        return self._await_ready(task, entry, owned, [])

    def _await_ready(self, task: Task, entry: dict, owned: OwnedProcess, stopped: list[str]) -> dict:
        outcome = model_launcher.wait_until_ready(owned, task.stopping)
        if outcome == "abandoned":
            raise OperationHandedOver
        output = "" if outcome == "ready" else model_launcher.log_tail(model_launcher.log_file_for(entry))
        if outcome == "exited":
            self._ledger.discard(owned)
        result = self._result(0 if outcome == "ready" else 1, stopped, output=output)
        if outcome == "ready":
            return result
        code = "provider.model.start_timeout" if outcome == "timeout" else "provider.model.start_failed"
        raise OperationFailed(code, result=result, config=owned.name, pid=owned.pid)

    # stop

    def check_stop(self, config: str, expected: str, acknowledged: list[str]) -> list[dict]:
        rows = self._catalog.live_rows()
        row = self._row(rows, config)
        if not row:
            raise ApiError("request.invalid_body", "No such launch configuration", field="config", reason="unknown_config")
        self._expect(rows, config, expected)
        if row.get("running"):
            self._require_acknowledged((row.get("service") or {}).get("other_models") or [], acknowledged)
        return rows

    def stop(self, task: Task) -> dict:
        params = task.params
        config = params["config"]
        with self.changing:
            row = self._row(self.check_stop(config, params["runtime_generation"], params["acknowledged_models"]), config)
            running = row.get("running")
            verified = self._verified()
            if not running:
                loading = next((item for item in verified if item.name == config), None)
                if loading is None:
                    return self._result(0, [])
                return self._end([loading], [], [])
            owner = next((item for item in verified if item.pid == process_group(running["pid"])), None)
            port = running.get("port") or row.get("port")
            if owner is None:
                left = [_left(row["name"], port, running["pid"], _NOT_OWNED)]
                raise OperationFailed("provider.model.not_owned", result=self._result(1, [], left), pid=running["pid"], port=port)
            others = _names((row.get("service") or {}).get("other_models") or [])
            foreign = self.port_use(int(port)).foreign if port else []
            return self._end([owner], others, [_left(None, port, pid, _NOT_OWNED) for pid in foreign])

    def check_stop_all(self, expected: str) -> list[dict]:
        rows = self._catalog.live_rows()
        by_config = {row["config"]: _process_of(row) for row in rows if row.get("config")}
        actual = self._generation.fleet_generation(by_config)
        if actual is None or actual != expected:
            raise ApiError(
                "conflict.runtime_generation", "Running models have changed", current_runtime_generation=actual
            )
        return rows

    def stop_all(self, task: Task) -> dict:
        with self.changing:
            rows = self.check_stop_all(task.params["runtime_generation"])
            verified = self._verified()
            groups = {item.pid for item in verified}
            stopped = [row["name"] for row in rows if row.get("running") and process_group(row["running"]["pid"]) in groups]
            strangers = [
                _left(row["name"], row["running"].get("port"), row["running"]["pid"], _NOT_OWNED)
                for row in rows
                if row.get("running") and process_group(row["running"]["pid"]) not in groups
            ]
            return self._end(verified, stopped, strangers, strangers_fail=True)

    def _end(self, entries: list[OwnedProcess], stopped: list[str], left: list[dict], *, strangers_fail=False) -> dict:
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(entries)))) as pool:
            ended = list(pool.map(self._ledger.stop, entries))
        stuck = [_left(e.name, e.port, e.pid, _STILL_RUNNING) for e, done in zip(entries, ended, strict=True) if not done]
        result = self._result(1 if stuck else 0, [] if stuck and len(entries) == 1 else stopped, stuck + left)
        if stuck:
            raise OperationFailed("provider.model.stop_failed", result=result, name=stuck[0]["name"], pid=stuck[0]["pid"])
        if left and strangers_fail:
            result["returncode"] = 1
            raise OperationFailed("provider.model.not_owned", result=result, pid=left[0]["pid"], port=left[0]["port"])
        return result

    def _result(self, code: int, stopped: list[str], left: list[dict] | None = None, *, output: str = "") -> dict:
        """Refresh what pages show, and say what was stopped and what was left alone."""
        state = {"state_refreshed": False, "state_updated_at": None}
        try:
            state = {"state_refreshed": True, "state_updated_at": self._catalog.after_action()}
        except Exception as exc:  # noqa: BLE001 the action itself already happened
            _LOG.warning("state refresh failed: %s", type(exc).__name__)
        return {"output": output, "returncode": code, **state, "stopped_models": stopped, "not_stopped": left or []}


def _process_of(row: dict) -> dict:
    return {"pid": (row.get("running") or {}).get("pid"), "started_at": row.get("process_started_at")}


def _names(models: list[dict]) -> list[str]:
    return [item["name"] for item in models]


def _left(name: str | None, port: object, pid: int | None, reason: str) -> dict:
    return {"name": name, "port": port, "pid": pid, "reason": reason}
