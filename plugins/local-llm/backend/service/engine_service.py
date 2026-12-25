from __future__ import annotations

import logging
import os
import sys
import time

from ..domain.terminal_text import clean_terminal_text
from ..errors import ApiError
from ..messages import Message, say
from ..read_models.engine_row import (
    accel_rows,
    engine_row,
    hw_is_apple_silicon,
    is_mlx_only_engine,
    venv_row,
)
from ..redaction import redact
from ..runtime_context import current, expand_user
from .operations import OperationFailed
from .refresh_gate import RefreshGate

_LOG = logging.getLogger("local_llm.runtime.engine_service")

ENGINES_VERSION_BUDGET_S = 1.2


class EngineService:
    def __init__(self, *, runner, probe, paths, models, hardware, catalog):
        self._runner = runner
        self._probe = probe
        self._paths = paths
        self._models = models
        self._hw = hardware
        self._catalog = catalog
        self._refresh_gate = RefreshGate("engines", min_interval_s=2.0, timeout_s=6.0)

    def engines(self, refresh=False):
        if not refresh:
            return self._build_engines(refresh=False)
        try:
            return self._refresh_gate.run(lambda: self._build_engines(refresh=True))
        except Exception as exc:  # noqa: BLE001 failed refresh returns cached view
            _LOG.warning(
                "local_llm.engines.refresh_failed error_type=%s",
                type(exc).__name__,
            )
            return self._build_engines(refresh=False)

    def _build_engines(self, *, refresh):
        t0 = time.perf_counter()
        apple_silicon = hw_is_apple_silicon(self._hw)
        visible_execs = [
            (name, execs)
            for name, execs in self._catalog.execs
            if apple_silicon or not is_mlx_only_engine(self._catalog.meta.get(name))
        ]
        pip_needed = any(
            (self._catalog.meta.get(name) or {}).get("manager") == "pip"
            for name, _ in visible_execs
        )
        venv = self._probe.mlx_venv() if pip_needed else ""
        probed = {e["name"]: e for e in self._probe.engines()}
        t_probe = time.perf_counter()
        installed = [
            name
            for name, _ in visible_execs
            if (probed.get(name) or {}).get("installed")
        ]
        if refresh:
            self._probe.invalidate_versions()
        vers = self._probe.versions(
            installed, budget=ENGINES_VERSION_BUDGET_S, refresh=refresh
        )
        t_ver = time.perf_counter()
        engines = []
        for name, execs in visible_execs:
            meta = self._catalog.meta.get(name) or {}
            p = probed.get(name) or {}
            ver = vers.get(name)
            engines.append(
                engine_row(
                    name,
                    execs[0],
                    meta,
                    p,
                    ver,
                    os.path.join(venv, "bin", "pip") if venv else "",
                )
            )
        ready = {e["name"]: e["installed"] for e in engines}
        visible_names = set(ready)

        drafts = []
        if apple_silicon:
            try:
                for m in self._models.list().get("models") or []:
                    if (m.get("asset_role") or "") == "draft":
                        drafts.append(m.get("name"))
            except Exception:  # noqa: BLE001
                pass
        accels = [
            a for a in accel_rows(ready, drafts) if a.get("engine") in visible_names
        ]
        t_models = time.perf_counter()
        _LOG.debug(
            "engines timing probe=%.3fs version=%.3fs (budget %.1fs, missing %s) models=%.3fs total=%.3fs",
            t_probe - t0,
            t_ver - t_probe,
            ENGINES_VERSION_BUDGET_S,
            [n for n in installed if vers.get(n) is None],
            t_models - t_ver,
            t_models - t0,
        )
        return {
            "is_apple_silicon": apple_silicon,
            "pip_needed": pip_needed,
            "venv": venv_row(
                venv,
                bool(venv and os.path.isdir(venv)),
                ("venv.from_setting" if current().env.get("MLX_VENV") else "venv.default")
                if pip_needed
                else None,
                visible=pip_needed,
            ),
            "engines": engines,
            "accels": accels,
        }

    def plan(self, name, action):
        meta = self._catalog.meta.get(name)
        apple_silicon = hw_is_apple_silicon(self._hw)
        if not meta or (not apple_silicon and is_mlx_only_engine(meta)):
            allowed = [
                n
                for n, m in self._catalog.meta.items()
                if apple_silicon or not is_mlx_only_engine(m)
            ]
            return 400, {
                "error": "provider.engine.unknown",
                "allowed": allowed,
            }
        mgr, pkg = meta.get("manager"), meta.get("package")
        probed = {e["name"]: e for e in self._probe.engines()}.get(name) or {}
        installed = bool(probed.get("installed"))
        venv = self._probe.mlx_venv()
        venv_ok = os.path.isdir(venv) and os.path.isfile(
            os.path.join(venv, "bin", "pip")
        )
        blockers: list[Message] = []
        notes: list[Message] = []

        if mgr == "brew" and not self._probe.has_brew():
            blockers.append(Message("no_brew", engine=name))
        if mgr == "pip" and not venv_ok:
            notes.append(Message("venv_missing", venv=venv))

        if action == "install":
            if installed:
                return 400, {"error": "provider.engine.already_installed"}
            cmd = (
                f"brew install {pkg}"
                if mgr == "brew"
                else f"{os.path.join(venv, 'bin', 'pip')} install {pkg}"
            )
        elif action == "uninstall":
            if not installed:
                return 400, {"error": "provider.engine.not_installed"}
            using = self._probe.configs_using(name)
            if using:
                blockers.append(Message("in_use", configs=", ".join(using)))
            cmd = (
                f"brew uninstall {pkg}"
                if mgr == "brew"
                else f"{os.path.join(venv, 'bin', 'pip')} uninstall -y {pkg}"
            )
            notes.append(Message("uninstall_keep_models"))
            if mgr == "brew":
                keep = {
                    m.get("package")
                    for n2, m in self._catalog.meta.items()
                    if n2 != name and m.get("manager") == "brew"
                }
                orphans, hits = self._probe.brew_collateral(pkg, keep)
                if hits:
                    blockers.append(Message("brew_collateral", hits=", ".join(hits)))
                elif orphans:
                    shown = ", ".join(orphans[:8]) + ("..." if len(orphans) > 8 else "")
                    notes.append(Message("brew_orphans", orphans=shown))
        else:
            return 400, {"error": "provider.engine.invalid_action"}

        return 200, {
            "name": name,
            "action": action,
            "command": cmd,
            "manager": mgr,
            "package": pkg,
            "installed": installed,
            "home": meta.get("home"),
            **say("alt", meta.get("alt")),
            "needs_brew": mgr == "brew",
            "version": self._probe.version(name) if installed else None,
            "venv": venv,
            "venv_ok": venv_ok,
            "formats": meta.get("formats") or [],
            **say("desc", meta.get("desc")),
            "blockers": [str(item) for item in blockers],
            "blocker_items": [{"code": item.code, "args": item.args} for item in blockers],
            "notes": [str(item) for item in notes],
            "note_items": [{"code": item.code, "args": item.args} for item in notes],
            "can_proceed": not blockers,
        }

    def check(self, name, action) -> dict:
        """Return the plan, or refuse when it cannot be carried out."""
        status, plan = self.plan(name, action)
        if status != 200:
            code = "request.invalid_body" if plan["error"] == "provider.engine.unknown" else "conflict.capability_unavailable"
            raise ApiError(code, "The engine cannot take this action", reason=plan["error"], allowed=plan.get("allowed"))
        if plan["blocker_items"]:
            raise ApiError(
                "conflict.capability_unavailable",
                "Something has to be done first",
                reason="provider.engine.operation_blocked",
                blockers=plan["blocker_items"],
            )
        return plan

    def run(self, name, action) -> dict:
        plan = self.check(name, action)
        if plan["manager"] == "brew":
            argv = ["brew", action, plan["package"]]
        else:
            pip = os.path.join(plan["venv"], "bin", "pip")
            argv = [pip, action, *(["-y"] if action == "uninstall" else []), plan["package"]]
        code, out = self._runner.run_rc(argv, timeout=self._catalog.op_timeout)
        self._probe.invalidate_versions()
        self._hw.invalidate()
        now = {e["name"]: e for e in self._probe.engines()}.get(name) or {}
        installed = bool(now.get("installed"))
        result = {
            "name": name,
            "action": action,
            "command": plan["command"],
            "returncode": code,
            "ok": code == 0,
            "installed": installed,
            "version": self._probe.version(name) if installed else None,
            "output": redact(clean_terminal_text(out)[-4000:]),
        }
        if code != 0:
            raise OperationFailed("provider.engine.operation_failed", result=result)
        return result

    def check_venv(self, path) -> str:
        real = os.path.realpath(expand_user((path or "").strip() or self._probe.mlx_venv()))
        home = os.path.realpath(self._paths.home())
        if not real.startswith(home + os.sep):
            raise ApiError("request.invalid_body", "Choose a place inside your home directory", field="path")
        return real

    def create_venv(self, path) -> dict:
        real = self.check_venv(path)
        pip = os.path.join(real, "bin", "pip")
        if os.path.isfile(pip):
            return {"path": real, "created": False, "returncode": 0, **say("note", "venv_exists"), "output": ""}
        code, out = self._runner.run_rc([sys.executable, "-m", "venv", real], timeout=300)
        created = code == 0 and os.path.isfile(pip)
        result = {
            "path": real,
            "created": created,
            "returncode": code,
            **say("note", "venv_created" if created else None),
            "output": redact(clean_terminal_text(out)[-2000:]),
        }
        if not created:
            raise OperationFailed("provider.engine.venv_create_failed", result=result)
        return result
