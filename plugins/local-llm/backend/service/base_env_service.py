from __future__ import annotations

import glob
import os
import shlex
import sys
import time

from ..messages import say
from ..read_models.base_env_row import (
    method_rows,
    normalize_package_name,
    package_rows,
    summary,
)
from ..read_models.engine_row import (
    hw_homebrew_prefix,
    hw_is_apple_silicon,
    is_mlx_only_engine,
)

PACKAGE_PROBE_BUDGET_S = 1.0


def _installed_packages(venv):
    found = {}
    deadline = time.monotonic() + PACKAGE_PROBE_BUDGET_S
    try:
        for d in glob.glob(
            os.path.join(venv, "lib", "python*", "site-packages", "*.dist-info")
        ):
            if time.monotonic() > deadline:
                return {}
            stem = os.path.basename(d)[: -len(".dist-info")]
            name, sep, version = stem.rpartition("-")
            if sep and name:
                found[normalize_package_name(name)] = version
    except OSError:
        return {}
    return found


class BaseEnvService:
    def __init__(self, *, runner, probe, hardware, catalog):
        self._runner = runner
        self._probe = probe
        self._hw = hardware
        self._catalog = catalog

    def base_env(self):
        apple_silicon = hw_is_apple_silicon(self._hw)
        brew_prefix = hw_homebrew_prefix(self._hw)
        visible_meta = {
            n: m
            for n, m in self._catalog.meta.items()
            if apple_silicon or not is_mlx_only_engine(m)
        }
        include_pip = any(m.get("manager") == "pip" for m in visible_meta.values())

        tools = {}
        for key, exe, why, home in self._catalog.base_tools:
            if not include_pip and key == "python3":
                continue
            t = self._probe.base_tool(exe)
            if not apple_silicon and key == "brew":
                why = "tool.brew_gguf"
            t.update({"name": key, **say("why", why), "home": home})
            tools[key] = t

        venv = self._probe.mlx_venv() if include_pip else ""
        venv_ok = False
        can_make_venv = False
        packages = []
        if include_pip:
            # Verify pip can execute so a broken venv directory is not reported ready.
            venv_pip = os.path.join(venv, "bin", "pip")
            if os.path.isfile(venv_pip):
                rc, _o = self._runner.run_rc([venv_pip, "--version"], timeout=15)
                venv_ok = rc == 0
            if tools.get("python3", {}).get("installed"):
                rc, _out = self._runner.run_rc(
                    ["bash", "-lc", f"{shlex.quote(sys.executable)} -c 'import venv'"],
                    timeout=20,
                )
                can_make_venv = rc == 0
            packages = package_rows(_installed_packages(venv)) if venv_ok else []

        methods = method_rows(
            engine_meta=visible_meta,
            venv=venv,
            venv_ok=venv_ok,
            can_make_venv=can_make_venv,
            brew_tool=tools["brew"],
            brew_prefix=brew_prefix,
            include_pip=include_pip,
        )
        ready_ids = [m["id"] for m in methods if m["ready"]]

        blocked = []
        for n, m in visible_meta.items():
            if m.get("manager") not in ready_ids:
                blocked.append(
                    {
                        "engine": n,
                        "needs": m.get("manager"),
                        "home": m.get("home"),
                        **say("alt", m.get("alt")),
                    }
                )

        return {
            "platform": self._hw.platform,
            "is_apple_silicon": apple_silicon,
            "brew_prefix": brew_prefix,
            "tools": list(tools.values()),
            "methods": methods,
            "ready_methods": ready_ids,
            "blocked_engines": blocked,
            **summary(methods, blocked),
            "venv": {
                "path": venv,
                "exists": venv_ok,
                "can_create": can_make_venv,
                "packages": packages,
            },
        }
