from __future__ import annotations

import hashlib
import logging
import os
import shlex
import sys
import time


from ..domain.terminal_text import clean_terminal_text
from ..read_models.engine_row import (
    accel_rows,
    engine_row,
    hw_is_apple_silicon,
    is_mlx_only_engine,
    venv_row,
)


from .refresh_gate import RefreshGate

from ..runtime_context import current, expand_user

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
                (
                    (
                        "MLX_VENV 环境变量"
                        if current().env.get("MLX_VENV")
                        else "默认 ~/mlx-env（MLX_VENV 未设）"
                    )
                    if pip_needed
                    else ""
                ),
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
        blockers, notes = [], []
        blocker_items, note_items = [], []

        if mgr == "brew" and not self._probe.has_brew():
            alt = meta.get("alt")
            blockers.append(
                "本机没有 Homebrew，这个引擎的一键安装用不了。"
                + (f"替代办法：{alt}。" if alt else "")
                + "也可以先自己装 Homebrew（brew.sh），装完回来这里就能一键装了。"
                + "（装 Homebrew 需要管理员密码、会改系统目录，管理台不代劳这一步。）"
            )
            blocker_items.append({"code": "no_brew", "args": {"engine": name}})
        if mgr == "pip" and not venv_ok:
            notes.append(f"Python 环境 {venv} 还不存在，需要先创建")
            note_items.append({"code": "venv_missing", "args": {"venv": venv}})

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
                blockers.append(
                    f"这些模型配置正在用它：{'、'.join(using)}。"
                    "卸载后它们会起不来——先在「已安装」里把配置改掉或删掉再回来。"
                )
                blocker_items.append(
                    {"code": "in_use", "args": {"configs": ", ".join(using)}}
                )
            cmd = (
                f"brew uninstall {pkg}"
                if mgr == "brew"
                else f"{os.path.join(venv, 'bin', 'pip')} uninstall -y {pkg}"
            )
            notes.append(
                "只卸引擎，**不动任何模型文件**。模型要删走「模型市场」的卸载。"
            )
            note_items.append({"code": "uninstall_keep_models", "args": {}})
            if mgr == "brew":
                keep = {
                    m.get("package")
                    for n2, m in self._catalog.meta.items()
                    if n2 != name and m.get("manager") == "brew"
                }
                orphans, hits = self._probe.brew_collateral(pkg, keep)
                if hits:
                    blockers.append(
                        f"卸它会连带卸掉 {'、'.join(hits)}，而那是别的引擎在用的——"
                        "先处理掉那个依赖关系再回来。"
                    )
                    blocker_items.append(
                        {"code": "brew_collateral", "args": {"hits": ", ".join(hits)}}
                    )
                elif orphans:
                    orphan_list = ", ".join(orphans[:8]) + (
                        "..." if len(orphans) > 8 else ""
                    )
                    notes.append(
                        f"brew 会顺带清掉这些没人再用的依赖：{'、'.join(orphans[:8])}"
                        + ("…" if len(orphans) > 8 else "")
                        + "。它们是装这个引擎时拉进来的。"
                    )
                    note_items.append(
                        {"code": "brew_orphans", "args": {"orphans": orphan_list}}
                    )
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
            "alt": meta.get("alt"),
            "needs_brew": mgr == "brew",
            "version": self._probe.version(name) if installed else None,
            "venv": venv,
            "venv_ok": venv_ok,
            "formats": meta.get("formats") or [],
            "desc": meta.get("desc"),
            "blockers": blockers,
            "blocker_items": blocker_items,
            "notes": notes,
            "note_items": note_items,
            "can_proceed": not blockers,
        }

    def op(self, name, action):
        code, plan = self.plan(name, action)
        if code != 200:
            return code, plan
        if plan["blockers"]:
            return 400, {
                "error": "provider.engine.operation_blocked",
                "blockers": plan["blockers"],
            }
        rc, out = self._runner.run_rc(
            ["bash", "-lc", plan["command"]], timeout=self._catalog.op_timeout
        )
        self._probe.invalidate_versions()
        self._hw.invalidate()
        ok = rc == 0
        now = {e["name"]: e for e in self._probe.engines()}.get(name) or {}
        body = {
            "name": name,
            "action": action,
            "command": plan["command"],
            "returncode": rc,
            "ok": ok,
            "installed": bool(now.get("installed")),
            "version": self._probe.version(name) if now.get("installed") else None,
            "output": clean_terminal_text(out)[-4000:],
        }
        if not ok:
            body["error"] = "provider.engine.operation_failed"
            return 400, body
        return 200, body

    def create_venv(self, path):
        path = (path or "").strip() or self._probe.mlx_venv()
        real = os.path.realpath(expand_user(path))
        home = os.path.realpath(self._paths.home())
        if not (real == home or real.startswith(home + os.sep)):
            # A path can itself contain a credential. Keep a correlation digest
            # in logs, while excluding the original path from logs and response.
            _LOG.warning(
                "Rejected venv path outside home (path_digest=%s, length=%d)",
                hashlib.sha256(real.encode("utf-8")).hexdigest()[:12],
                len(real),
            )
            # Preserve the legacy string error shape and HTTP status. The SDK
            # resolves this exact registered code to its localized safe text.
            return 400, {"error": "request.invalid_body"}
        if os.path.isdir(os.path.join(real, "bin")) and os.path.isfile(
            os.path.join(real, "bin", "pip")
        ):
            return 200, {
                "path": real,
                "created": False,
                "note": "这个环境已经存在，直接用它",
                "note_code": "venv_exists",
            }
        rc, out = self._runner.run_rc(
            [
                "bash",
                "-lc",
                f"{shlex.quote(sys.executable)} -m venv {shlex.quote(real)}",
            ],
            timeout=300,
        )
        ok = rc == 0 and os.path.isfile(os.path.join(real, "bin", "pip"))
        return (200 if ok else 400), {
            "path": real,
            "created": ok,
            "returncode": rc,
            "error": None if ok else "provider.engine.venv_create_failed",
            "note": (
                "建好了。注意：启动模型时认的是 $MLX_VENV 或 ~/mlx-env，"
                "建到别处的话要设 MLX_VENV 环境变量它才用得上。"
            )
            if ok
            else None,
            "note_code": "venv_created" if ok else None,
            "output": clean_terminal_text(out)[-2000:],
        }
