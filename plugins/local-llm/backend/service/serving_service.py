"""Start and stop models, touching only processes the ledger proves to be the plugin's own."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import socket
import tempfile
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
from ..adapters.write_gate import GATE
from ..domain.launch_command import (
    UnsupportedCommandError,
    default_text,
    launch_argv,
    serves_a_directory,
)
from ..domain.model_compatibility import assess_compatibility
from ..domain.model_config import known_facts
from ..errors import ApiError
from ..host import model_launcher
from ..host.commands import TCP
from ..host.runtime_lock import RuntimeLock
from ..redaction import redact, redact_line
from ..runtime_context import current, expand_user
from .operations import OperationFailed, OperationHandedOver, Task

_LOG = logging.getLogger("local_llm.serving")
_NOT_OWNED, _STILL_RUNNING, _UNCLEAR = "not_owned", "still_running", "unclear"
_PORT_FLAG_RE = re.compile(r"(--port(?:=|\s+))(?:'\d+'|\"\d+\"|\d+)")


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
    def _check_compatibility(entry: dict, argv: list[str]) -> None:
        model_path = Path(expand_user(str(entry["path"])))
        cfg: dict = {}
        try:
            raw = json.loads((model_path / "config.json").read_text(encoding="utf-8"))
            cfg = known_facts(raw)
        except (OSError, ValueError, RecursionError):
            cfg = {}
        has_custom = bool(
            cfg.get("model_file") is not None
            or (isinstance(cfg.get("auto_map"), dict) and cfg["auto_map"])
        )
        if not has_custom:
            try:
                has_custom = any(not name.startswith(".") and name.endswith(".py") for name in os.listdir(model_path))
            except OSError:
                has_custom = False
        engine = "omlx" if _is_shared(entry, argv) else str(entry.get("engine") or "mlx_lm")
        compat = assess_compatibility(
            model_type=cfg.get("model_type"),
            engine=engine,
            architectures=cfg.get("architectures"),
            custom_code_detected=has_custom,
            mlx_venv=current().mlx_venv,
        )
        if not compat["runnable"]:
            args = compat["unsupported_reason_args"] or {}
            raise ApiError(
                "conflict.capability_unavailable",
                compat["unsupported_reason"],
                reason=compat["unsupported_reason_code"],
                model_type=compat["model_type"],
                engine=compat["engine"],
                suggested_engines=compat["suggested_engines"],
                suggested=args.get("suggested", ""),
            )

    def _allocate_free_port(self, current_port: int) -> int:
        context = current()
        snap = TCP.read(force=True)
        if snap["error"]:
            raise ApiError(
                "conflict.capability_unavailable",
                "Listening ports cannot be read",
                reason="port_owner_unknown",
                port=current_port,
            )
        taken: set[int] = set(context.protected_ports)
        if context.gateway_port:
            taken.add(context.gateway_port)
        for port_str in snap["listen"]:
            if str(port_str).isdigit():
                taken.add(int(port_str))
        for item in self._recorded():
            if item.port:
                taken.add(int(item.port))
        for row in _configurations():
            if type(row.get("port")) is int:
                taken.add(row["port"])
        start = context.models_base_port if context.models_base_port is not None else current_port + 1
        for candidate in range(max(1, start), 65536):
            if candidate in taken:
                continue
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.bind(("127.0.0.1", candidate))
                return candidate
            except OSError:
                continue
            finally:
                sock.close()
        raise ApiError(
            "conflict.capability_unavailable",
            "No free port is available",
            reason="port_occupied",
            port=current_port,
        )

    @staticmethod
    def _rewrite_entry_port(entry: dict, new_port: int) -> dict:
        updated = {**entry, "port": new_port}
        raw_cmd = str(entry.get("cmd") or "").strip()
        if not raw_cmd or raw_cmd == default_text(entry):
            updated["cmd"] = default_text(updated)
            return updated
        replaced, count = _PORT_FLAG_RE.subn(rf"\g<1>{new_port}", raw_cmd)
        if count == 0:
            raise ApiError(
                "conflict.capability_unavailable",
                "Cannot update the port in this edited command",
                reason="provider.model.command_unsupported",
            )
        updated["cmd"] = replaced
        return updated

    @staticmethod
    def _persist_reassigned_port(config: str, new_entry: dict) -> None:
        conf_path = current().models_conf
        with GATE.writing():
            document = json.loads(conf_path.read_text(encoding="utf-8"))
            rows = document.get("configs") if isinstance(document, dict) else None
            if not isinstance(rows, list):
                raise ApiError("request.invalid_body", "No such launch configuration", field="config", reason="unknown_config")
            matched = False
            for idx, row in enumerate(rows):
                if isinstance(row, dict) and row.get("config") == config:
                    rows[idx] = {**row, "port": new_entry["port"], "cmd": new_entry["cmd"]}
                    matched = True
                    break
            if not matched:
                raise ApiError("request.invalid_body", "No such launch configuration", field="config", reason="unknown_config")
            encoded = (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            previous = None
            try:
                previous = conf_path.stat().st_mtime_ns
            except OSError:
                pass
            fd, staged = tempfile.mkstemp(prefix=".models-port-", suffix=".tmp", dir=str(conf_path.parent))
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(encoded)
                os.replace(staged, conf_path)
            except BaseException:
                Path(staged).unlink(missing_ok=True)
                raise
            current_stat = conf_path.stat()
            if previous is not None and current_stat.st_mtime_ns <= previous:
                os.utime(conf_path, ns=(current_stat.st_atime_ns, previous + 1000))

    @staticmethod
    def _require_acknowledged(
        others: list[dict],
        acknowledged: list[str],
        *,
        port: int | None = None,
        shared: bool = True,
    ) -> None:
        if any(item["name"] not in acknowledged for item in others):
            extra: dict = {"other_models": others}
            if port is not None:
                extra["port"] = port
                extra["conflict_kind"] = "shared_service" if shared else "port_conflict"
                extra["can_reassign_port"] = not shared
            raise ApiError(
                "conflict.runtime_generation",
                "Other models share this service" if shared else "Another model uses this port",
                reason="shared_service",
                **extra,
            )

    # start

    def check_start(
        self,
        config: str,
        acknowledged: list[str],
        *,
        reassign_port: bool = False,
        allow_write: bool = False,
    ) -> tuple[dict, dict[str, str], list[str], list[OwnedProcess], list[dict]]:
        """Refuse anything that would need to stop a process we cannot prove is ours."""
        entry = configuration(config)
        if entry is None:
            raise ApiError("request.invalid_body", "No such launch configuration", field="config", reason="unknown_config")
        extra, argv = self._arguments(entry)
        self._check_compatibility(entry, argv)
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
        shared = _is_shared(entry, argv)
        settings = None
        if shared:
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
            unacked = [item for item in others if item["name"] not in acknowledged]
            if unacked and reassign_port and not shared:
                new_port = self._allocate_free_port(port)
                new_entry = self._rewrite_entry_port(entry, new_port)
                new_extra, new_argv = self._arguments(new_entry)
                # Re-validate trust_remote_code after rewriting port/cmd so guards cannot be bypassed.
                new_rejection = self._trust_guard.verify_start_allowed(new_entry, new_argv)
                if new_rejection is not None:
                    raise ApiError(
                        "conflict.capability_unavailable",
                        new_rejection["error"],
                        reason=new_rejection["code"],
                        model=new_rejection["model"],
                        folder=redact(new_rejection["path"]),
                        remedy=_remedy(new_rejection),
                        requires_reconfirmation=True,
                    )
                new_argv[0] = self._program(new_argv[0])
                new_use = self.port_use(new_port)
                if new_use.foreign or new_use.owned:
                    raise ApiError(
                        "conflict.capability_unavailable",
                        "Another program uses this port",
                        reason="port_occupied",
                        port=new_port,
                        pids=new_use.foreign,
                    )
                if allow_write:
                    self._persist_reassigned_port(config, new_entry)
                entry = new_entry
                argv = new_argv
                env = model_launcher.launch_environment(new_extra, program=new_argv[0], settings=None)
                ending = earlier
                others = []
            else:
                self._require_acknowledged(others, acknowledged, port=port, shared=shared)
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
        reassign_port = bool(task.params.get("reassign_port"))
        with self.changing:
            original_port = (configuration(config) or {}).get("port") if reassign_port else None
            if reassign_port:
                entry, env, argv, ending, others = self.check_start(
                    config, task.params["acknowledged_models"], reassign_port=True, allow_write=True
                )
            else:
                entry, env, argv, ending, others = self.check_start(config, task.params["acknowledged_models"])
            previous_port = (
                original_port
                if (reassign_port and original_port is not None and entry.get("port") != original_port)
                else None
            )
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
            shared = _is_shared(entry, argv)
            try:
                if shared:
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
        return self._await_ready(
            task, entry, owned, _names(others), cache, shared=shared, previous_port=previous_port
        )

    def continue_start(self, task: Task) -> dict:
        """Wait on for a model an earlier plugin process launched."""
        config = task.params["config"]
        entry = configuration(config)
        owned = next((item for item in self._ledger.verified() if item.name == config and item.role == ROLE_MODEL), None)
        if entry is None or owned is None:
            raise OperationFailed("operation.interrupted")
        try:
            _extra, argv = self._arguments(entry)
            shared = _is_shared(entry, argv)
        except ApiError:
            shared = entry.get("engine") == "omlx"
        return self._await_ready(task, entry, owned, [], shared=shared)

    def _await_ready(
        self,
        task: Task,
        entry: dict,
        owned: OwnedProcess,
        stopped: list[str],
        cache: dict | None = None,
        *,
        shared: bool = False,
        previous_port: int | None = None,
    ) -> dict:
        model_id = entry.get("model_id") or entry.get("path")
        log_path = model_launcher.log_file_for(entry)
        outcome, detail = model_launcher.probe_ready(
            owned, task.stopping, model_id=model_id, shared=shared, log_path=log_path
        )
        if outcome == "abandoned":
            raise OperationHandedOver
        left: list[dict] = []
        if outcome == "ready":
            output = (
                f"Started {entry['config']} on port {entry['port']} (moved from {previous_port})"
                if previous_port is not None
                else ""
            )
            return {
                **self._result(0, stopped, output=output),
                "disk_cache": cache,
                "port": entry["port"],
                "reassigned_from_port": previous_port,
            }
        # Reclaim failed or timed-out processes we own so the model does not stay stuck as running.
        if outcome == "exited":
            self._ledger.discard(owned)
        else:
            if not self._ledger.stop(owned):
                _LOG.warning("failed to stop unhealthy model: config=%s pid=%d", owned.name, owned.pid)
                left.append(_left(owned.name, owned.port, owned.pid, _STILL_RUNNING))
        tail = model_launcher.log_tail(log_path)
        detail = redact_line(detail, limit=300) if detail else ""
        if detail and detail not in tail:
            output = f"{detail}\n{tail}".strip()
        else:
            output = tail
        reason_text = detail or _last_meaningful_line(tail)
        result = {
            **self._result(1, stopped, left, output=output),
            "disk_cache": cache,
            "reason": reason_text or None,
            "log_file": log_path.name,
        }
        code = "provider.model.start_timeout" if outcome == "timeout" else "provider.model.start_failed"
        raise OperationFailed(
            code,
            result=result,
            config=owned.name,
            pid=owned.pid,
            detail=reason_text or None,
            log_file=log_path.name,
        )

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


def _last_meaningful_line(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


def _left(name: str | None, port: object, pid: int | None, reason: str) -> dict:
    return {"name": name, "port": port, "pid": pid, "reason": reason}
