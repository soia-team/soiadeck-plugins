from __future__ import annotations

import json
import os
import shutil
import threading
import time

from ..runtime_context import current
from ..adapters.engine_catalog import ENGINE_EXECS, ENGINE_META

VERSION_CACHE_TTL_S = 60.0


def _which(name):
    return shutil.which(name, path=current().child_env().get("PATH"))


class EngineProbeAdapter:
    def __init__(self, runner, paths):
        self._runner = runner
        self._paths = paths
        self._ver_cache = {}
        self._ver_lock = threading.Lock()
        self._ver_gen = 0
        self._ver_inflight = {}

    # ---------- venv ----------

    def mlx_venv(self):
        return current().mlx_venv

    def invalidate_versions(self):
        with self._ver_lock:
            self._ver_cache.clear()
            self._ver_inflight.clear()
            self._ver_gen += 1

    def engines(self):
        refs = {}
        try:
            doc = json.loads(open(self._paths.models_conf(), encoding="utf-8").read())
            for c in (doc or {}).get("configs") or []:
                cmd = (c.get("cmd") or "").split()
                if cmd:
                    refs.setdefault(cmd[0], []).append(c.get("config") or "?")
        except (OSError, ValueError):
            pass
        venv_bin = os.path.join(
            current().mlx_venv,
            "bin",
        )
        out = []
        for name, execs in ENGINE_EXECS:
            found, how, exe = None, None, execs[0]
            for cand_exe in execs:
                cand = os.path.join(venv_bin, cand_exe)
                if os.path.isfile(cand) and os.access(cand, os.X_OK):
                    found, how, exe = cand, f"Python 环境（{venv_bin}）", cand_exe
                    break
                p = _which(cand_exe)
                if p:
                    found, how, exe = p, f"PATH（{p}）", cand_exe
                    break
            cfgs = refs.get(exe) or refs.get(name)
            how_code = None
            how_args = None
            if cfgs:
                how = f"启动配置 {'/'.join(cfgs)} 引用；" + (how or "二进制未找到")
                if not found:
                    how_code = "serve_missing"
                    how_args = {"configs": "/".join(cfgs)}
            elif not found:
                how = "未找到"
                how_code = "not_found"
            out.append(
                {
                    "name": name,
                    "installed": bool(found),
                    "path": found,
                    "how": how,
                    "how_code": how_code,
                    "how_args": how_args,
                }
            )
        return out

    def _home(self):
        return self._paths.home()

    def _ver_get(self, key):
        with self._ver_lock:
            hit = self._ver_cache.get(key)
        if hit is not None and hit[1] > time.monotonic():
            return hit[0]
        return None

    def _ver_put(self, key, val, gen):
        with self._ver_lock:
            if gen == self._ver_gen:
                self._ver_cache[key] = (val, time.monotonic() + VERSION_CACHE_TTL_S)

    def _probe_and_cache(self, key, name, gen):
        try:
            val = self._probe_version(name)
        except Exception:  # noqa: BLE001
            val = None
        if val is not None:
            self._ver_put(key, val, gen)
        return val

    def version(self, name):
        key = (self._home(), name)
        hit = self._ver_get(key)
        if hit is not None:
            return hit
        with self._ver_lock:
            gen = self._ver_gen
        return self._probe_and_cache(key, name, gen)

    def cached_versions(self, names):
        home = self._home()
        return {name: self._ver_get((home, name)) for name in names}

    def versions(self, names, budget, *, refresh=False):
        if not refresh:
            return self.cached_versions(names)
        home = self._home()
        out, waits = {}, []
        for name in names:
            key = (home, name)
            hit = self._ver_get(key)
            if hit is not None:
                out[name] = hit
                continue
            out[name] = None
            with self._ver_lock:
                t = self._ver_inflight.get(key)
                if t is not None and t.is_alive():
                    continue
                gen = self._ver_gen
                t = threading.Thread(
                    target=self._probe_and_cache,
                    args=(key, name, gen),
                    name=f"soiadeck-llm-engine-version-{name}",
                    daemon=True,
                )
                self._ver_inflight[key] = t
                t.start()
            waits.append((name, key, t))
        deadline = time.monotonic() + budget
        for name, key, t in waits:
            t.join(max(0.0, deadline - time.monotonic()))
            if not t.is_alive():
                out[name] = self._ver_get(key)
        return out

    def _probe_version(self, name):
        meta = ENGINE_META.get(name) or {}
        pkg, mgr = meta.get("package"), meta.get("manager")
        if not pkg:
            return None
        if mgr == "pip":
            pip = os.path.join(self.mlx_venv(), "bin", "pip")
            if not os.path.isfile(pip):
                return None
            out = self._runner.run([pip, "show", pkg], timeout=12)
            if out and "<error" not in out:
                for line in out.splitlines():
                    if line.lower().startswith("version:"):
                        return line.split(":", 1)[1].strip()
            return None
        if mgr == "brew":
            if not _which("brew"):
                return None
            out = self._runner.run(["brew", "list", "--versions", pkg], timeout=20)
            if out and "<error" not in out and out.strip():
                parts = out.split()
                if len(parts) >= 2:
                    return parts[1]
        return None

    def configs_using(self, name):
        execs = dict(ENGINE_EXECS).get(name) or ()
        out = []
        try:
            doc = json.loads(open(self._paths.models_conf(), encoding="utf-8").read())
            for c in (doc or {}).get("configs") or []:
                head = (c.get("cmd") or "").split()
                if head and (head[0] in execs or head[0] == name):
                    out.append(c.get("config") or "?")
        except (OSError, ValueError):
            pass
        return out

    def brew_collateral(self, pkg, keep_names):
        if not _which("brew"):
            return [], []
        deps = self._runner.run(["brew", "deps", "--installed", pkg], timeout=60)
        if not deps or "<error" in deps:
            return [], []
        orphans, hits = [], []
        for dep in [d.strip() for d in deps.splitlines() if d.strip()][:40]:
            users = self._runner.run(["brew", "uses", "--installed", dep], timeout=40)
            names = [
                u.strip()
                for u in (users or "").splitlines()
                if u.strip() and "<error" not in u
            ]
            if len(names) <= 1:
                orphans.append(dep)
                if dep in keep_names:
                    hits.append(dep)
        return orphans, hits

    def base_tool(self, exe):
        path = _which(exe)
        if not path:
            return {"installed": False, "path": None, "version": None}
        ver = self._runner.run([exe, "--version"], timeout=10)
        if not ver or "<error" in ver:
            ver = None
        else:
            ver = ver.strip().splitlines()[0][:60]
        return {"installed": True, "path": path, "version": ver}

    def has_brew(self):
        return bool(_which("brew"))

    def has_aria2c(self):
        return bool(_which("aria2c"))
