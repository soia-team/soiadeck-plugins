"""Start and stop models, touching only processes the ledger proves to be the plugin's own."""

from __future__ import annotations

import contextlib
import json
import logging
import os
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..adapters import engine_cache
from ..adapters.process_ledger import (
    ROLE_MODEL,
    LedgerDamagedError,
    OwnedProcess,
    ProcessLedger,
    ProcessTableError,
    StillRunningError,
    process_group,
)
from ..domain.launch_command import (
    UnsupportedCommandError,
    launch_argv,
    serves_a_directory,
)
from ..errors import ApiError
from ..host import model_launcher
from ..host.commands import TCP
from ..host.runtime_lock import RuntimeLock
from ..redaction import redact
from ..runtime_context import current, expand_user
from .operations import OperationFailed, OperationHandedOver, Task

_LOG = logging.getLogger("local_llm.serving")
_NOT_OWNED, _STILL_RUNNING, _UNCLEAR = "not_owned", "still_running", "unclear"


def _configurations() -> list[dict]:
    try:
        document = json.loads(current().models_conf.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = document.get("configs") if isinstance(document, dict) else None
    return [row for row in rows if isinstance(row, dict) and row.get("path")] if isinstance(rows, list) else []


def configuration(name: str) -> dict | None:
    """Read one launch configuration as it is on disk right now."""
    return next((row for row in _configurations() if row.get("config") == name and type(row.get("port")) is int), None)


def _remedy(rejection: dict) -> str:
    """What the user can do: ``confirm``, ``move_or_replace`` the model, or ``edit_command``."""
    kind = rejection["code"].rpartition("trust_remote_code_")[2]
    if kind in ("path_mismatch", "model_not_named", "model_not_local", "hub_cache", "engine_settings", "unverified"):
        return "edit_command"
    if kind in ("not_authorized", "digest_missing", "digest_mismatch"):
        folder = os.path.realpath(rejection["path"])
        for row in _configurations():
            if os.path.realpath(expand_user(str(row["path"]))) == folder:
                # Only a model with a process of its own can be confirmed.
                return "confirm" if row.get("engine") == "mlx_lm" and not row.get("draft") else "move_or_replace"
    return "move_or_replace"


class PortUse:
    """Who listens on one port, split by whether the ledger confirms them."""

    def __init__(self, owned: list[OwnedProcess], foreign: list[int]):
        self.owned, self.foreign = owned, foreign


class ServingService:
    def __init__(
        self, *, ledger: ProcessLedger, catalog, generation, trust_guard, lock: RuntimeLock, stop_gateway: Callable[[], bool]
    ):
        self._ledger = ledger
        self._catalog = catalog
        self._generation = generation
        self._trust_guard = trust_guard
        self._stop_gateway = stop_gateway
        # Held while processes are being replaced, so no request reaches one that is changing.
        self.changing = lock.changing()

    # what is there

    @staticmethod
    @contextlib.contextmanager
    def _ledger_readable() -> Iterator[None]:
        try:
            yield
        except LedgerDamagedError as exc:
            raise ApiError(
                "conflict.capability_unavailable", "The process ledger is damaged", reason="ledger_damaged"
            ) from exc
        except ProcessTableError as exc:
            raise ApiError(
                "conflict.capability_unavailable", "The process list cannot be read", reason="port_owner_unknown"
            ) from exc

    def _recorded(self) -> list[OwnedProcess]:
        with self._ledger_readable():
            return self._ledger.verified()

    def _verified(self) -> list[OwnedProcess]:
        return [entry for entry in self._recorded() if entry.role == ROLE_MODEL]

    def _affected(self, rows: list[dict], entries: list[OwnedProcess], config: str) -> tuple[list[dict], int | None]:
        """Other models that end with these processes, and a port whose models are not all known."""
        listen = TCP.read()["listen"]
        by_config = {row.get("config"): row for row in rows}
        found: dict[str, dict] = {}
        unknown = None
        for entry in entries:
            heard = {int(port) for port, pids in listen.items() if entry.pid in map(process_group, pids)}
            for port in sorted(heard | {entry.port}):
                models, complete = self._catalog.on_port(rows, port)
                found.update((item["name"], item) for item in models if item["config"] != config)
                unknown = unknown if complete else port
            # One that is still loading may not be recognised by its port yet.
            row = by_config.get(entry.name)
            if not heard and entry.name != config and row is not None:
                item = {"name": row["name"], "config": entry.name, "state": row.get("state"), "role": "main"}
                found.setdefault(row["name"], item)
        return list(found.values()), unknown

    def port_use(self, port: int) -> PortUse:
        snap = TCP.read(force=True)
        if snap["error"]:
            raise ApiError(
                "conflict.capability_unavailable", "Listening ports cannot be read", reason="port_owner_unknown", port=port
            )
        recorded = self._recorded()
        verified = {entry.pid: entry for entry in recorded if entry.role == ROLE_MODEL}
        # One that is still loading does not listen yet, but it will want this port.
        owned = {entry.pid: entry for entry in verified.values() if entry.port == port}
        # The gateway is ours too, but it is never stopped to make room for a model.
        foreign = [entry.pid for entry in recorded if entry.role != ROLE_MODEL and entry.port == port and entry.pid]
        for pid in snap["listen"].get(str(port), []):
            entry = verified.get(process_group(pid))
            if entry is None:
                if process_group(pid) not in foreign:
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

    def check_start(self, config: str, acknowledged: list[str]) -> tuple[dict, dict[str, str], list[str], list[OwnedProcess], list[dict]]:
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
                model=rejection["model"],
                folder=redact(rejection["path"]),
                remedy=_remedy(rejection),
                requires_reconfirmation=True,
            )
        # Resolved before anything is stopped.
        argv[0] = self._program(argv[0])
        settings = None
        if _is_shared(entry, argv):
            settings = self._engine_settings(config)
            argv += ["--base-path", str(settings)]
        env = model_launcher.launch_environment(extra, program=argv[0], settings=settings)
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
        # The same model may still run elsewhere, on the port it was configured for earlier.
        earlier = [item for item in self._verified() if (item.name, item.role) == (config, ROLE_MODEL)]
        ending = list({item.pid: item for item in (*use.owned, *earlier)}.values())
        others: list[dict] = []
        if ending:
            others, unknown = self._affected(self._catalog.live_rows(), ending, config)
            if unknown is not None:
                raise ApiError(
                    "conflict.capability_unavailable",
                    "It is not known which models use this port",
                    reason="port_owner_unknown",
                    port=unknown,
                )
            self._require_acknowledged(others, acknowledged)
        return entry, env, argv, ending, others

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
    def _engine_settings(config: str) -> Path:
        try:
            return model_launcher.engine_settings(config)
        except OSError as exc:
            raise ApiError(
                "conflict.capability_unavailable",
                "The engine's private settings directory cannot be used",
                reason="provider.model.settings_unavailable",
                detail=type(exc).__name__,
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
            entry, env, argv, ending, others = self.check_start(config, task.params["acknowledged_models"])
            for occupant in ending:
                if not self._ledger.stop(occupant):
                    raise OperationFailed(
                        "provider.model.stop_failed",
                        result=self._result(1, [], [_left(occupant.name, occupant.port, occupant.pid, _STILL_RUNNING)]),
                        name=occupant.name,
                        pid=occupant.pid,
                    )
            task.raise_if_stopping()
            cache = None
            try:
                if _is_shared(entry, argv):
                    argv, cache = engine_cache.bounded(argv, Path(env["OMLX_BASE_PATH"]), config)
                with self._ledger_readable():
                    owned, _log = model_launcher.start(self._ledger, entry, argv, env)
            except StillRunningError as exc:
                raise OperationFailed(
                    "provider.model.stop_failed", result=self._result(1, _names(others)), name=config
                ) from exc
            except OSError as exc:
                raise OperationFailed(
                    "provider.model.start_failed", result=self._result(1, _names(others)), detail=type(exc).__name__
                ) from exc
        return self._await_ready(task, entry, owned, _names(others), cache)

    def continue_start(self, task: Task) -> dict:
        """Wait on for a model an earlier plugin process launched."""
        config = task.params["config"]
        entry = configuration(config)
        owned = next((item for item in self._ledger.verified() if item.name == config and item.role == ROLE_MODEL), None)
        if entry is None or owned is None:
            raise OperationFailed("operation.interrupted")
        return self._await_ready(task, entry, owned, [])

    def _await_ready(
        self, task: Task, entry: dict, owned: OwnedProcess, stopped: list[str], cache: dict | None = None
    ) -> dict:
        outcome = model_launcher.wait_until_ready(owned, task.stopping)
        if outcome == "abandoned":
            raise OperationHandedOver
        output = "" if outcome == "ready" else model_launcher.log_tail(model_launcher.log_file_for(entry))
        if outcome == "exited":
            self._ledger.discard(owned)
        result = {**self._result(0 if outcome == "ready" else 1, stopped, output=output), "disk_cache": cache}
        if outcome == "ready":
            return result
        code = "provider.model.start_timeout" if outcome == "timeout" else "provider.model.start_failed"
        raise OperationFailed(code, result=result, config=owned.name, pid=owned.pid)

    # stop

    def check_stop(
        self, config: str, expected: str, acknowledged: list[str]
    ) -> tuple[dict, OwnedProcess | None, list[dict]]:
        """Return the model, the process of ours that holds it, and who else would end with it."""
        rows = self._catalog.live_rows()
        row = self._row(rows, config)
        if not row:
            raise ApiError("request.invalid_body", "No such launch configuration", field="config", reason="unknown_config")
        self._expect(rows, config, expected)
        pid = (row.get("running") or {}).get("pid")
        verified = self._verified()
        if pid:
            owner = next((item for item in verified if item.pid == process_group(pid)), None)
        else:
            # Not seen running, or not known: only a record under its own name leads to a process.
            owner = next((item for item in verified if (item.name, item.role) == (config, ROLE_MODEL)), None)
        others = self._affected(rows, [owner], config)[0] if owner is not None else []
        self._require_acknowledged(others, acknowledged)
        return row, owner, others

    def stop(self, task: Task) -> dict:
        params = task.params
        config = params["config"]
        with self.changing:
            row, owner, others = self.check_stop(config, params["runtime_generation"], params["acknowledged_models"])
            running = row.get("running") or {}
            pid, port = running.get("pid"), running.get("port") or row.get("port")
            if owner is None and pid:
                left = [_left(row["name"], port, pid, _NOT_OWNED)]
                raise OperationFailed("provider.model.not_owned", result=self._result(1, [], left), pid=pid, port=port)
            if owner is None and row.get("state") == "unknown":
                left = [_left(row["name"], port, None, _UNCLEAR)]
                raise OperationFailed("provider.model.state_unclear", result=self._result(1, [], left), port=port)
            if owner is None:
                return self._result(0, [])
            foreign = self.port_use(int(port)).foreign if port else []
            return self._end([owner], _names(others), [_left(None, port, item, _NOT_OWNED) for item in foreign])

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
            # What a process of ours may hold ends with it, whether or not it said so.
            covered = {item.name for item in verified}
            ports = {str(item.port) for item in verified}
            stopped, left = [], []
            for row in rows:
                running = row.get("running") or {}
                pid, port = running.get("pid"), running.get("port") or row.get("port")
                if pid and process_group(pid) in groups:
                    stopped.append(row["name"])
                elif pid:
                    left.append(_left(row["name"], port, pid, _NOT_OWNED))
                elif row.get("state") == "unknown" and row.get("config") not in covered and str(port) not in ports:
                    left.append(_left(row["name"], port, None, _UNCLEAR))
            try:
                return self._end(verified, stopped, left, left_fails=True)
            finally:
                self._stop_gateway()

    def _end(self, entries: list[OwnedProcess], stopped: list[str], left: list[dict], *, left_fails=False) -> dict:
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(entries)))) as pool:
            ended = list(pool.map(self._ledger.stop, entries))
        stuck = [_left(e.name, e.port, e.pid, _STILL_RUNNING) for e, done in zip(entries, ended, strict=True) if not done]
        result = self._result(1 if stuck else 0, [] if stuck and len(entries) == 1 else stopped, stuck + left)
        if stuck:
            raise OperationFailed("provider.model.stop_failed", result=result, name=stuck[0]["name"], pid=stuck[0]["pid"])
        if left and left_fails:
            result["returncode"] = 1
            known = next((item for item in left if item["reason"] == _NOT_OWNED), None)
            if known is None:
                raise OperationFailed("provider.model.state_unclear", result=result, port=left[0]["port"])
            raise OperationFailed("provider.model.not_owned", result=result, pid=known["pid"], port=known["port"])
        return result

    def _result(self, code: int, stopped: list[str], left: list[dict] | None = None, *, output: str = "") -> dict:
        """Refresh what pages show, and say what was stopped and what was left alone."""
        state = {"state_refreshed": False, "state_updated_at": None}
        try:
            state = {"state_refreshed": True, "state_updated_at": self._catalog.after_action()}
        except Exception as exc:  # noqa: BLE001 the action itself already happened
            _LOG.warning("state refresh failed: %s", type(exc).__name__)
        return {"output": output, "returncode": code, **state, "stopped_models": stopped, "not_stopped": left or []}


def _is_shared(entry: dict, argv: list[str]) -> bool:
    return entry.get("engine") == "omlx" or serves_a_directory(argv)


def _process_of(row: dict) -> dict:
    return {"pid": (row.get("running") or {}).get("pid"), "started_at": row.get("process_started_at")}


def _names(models: list[dict]) -> list[str]:
    return [item["name"] for item in models]


def _left(name: str | None, port: object, pid: int | None, reason: str) -> dict:
    return {"name": name, "port": port, "pid": pid, "reason": reason}
