from __future__ import annotations

import logging
import os
import re
import threading
import time

from ..domain.model_config import known_facts
from ..domain.rescan_coordinator import RescanCoordinator
from ..messages import Message, fields, say
from ..ports.asset_filesystem import AssetFilesystemPort
from ..ports.fit_calculator import FitCalculatorPort
from ..ports.gguf_reader import GgufReaderPort
from ..ports.gpu_probe import GpuProbePort
from ..ports.hardware_profile import HardwareProfilePort
from ..ports.inference_snapshot import InferenceSnapshotPort
from ..ports.local_inference_http import (
    LocalInferenceHttpError,
    LocalInferenceHttpPort,
)
from ..ports.model_code_digest import ModelCodeDigestPort
from ..ports.model_detail_log import ModelDetailLogPort
from ..ports.model_paths import ModelPathsPort
from ..ports.model_repository import ModelRepositoryPort
from ..ports.runtime_generation import RuntimeGenerationPort
from ..ports.serve_config import ServeConfigPort
from ..ports.serve_config_generator import ServeConfigGeneratorPort
from ..read_models.fit_projection import (
    LocalArchCache,
    config_summary_from_cfg,
    detail_fit_fields,
    extract_asset_arch_facts,
)
from ..read_models.model_list import (
    active_downloads_by_path,
    compose_model_row,
    download_progress_for,
)
from ..redaction import redact_line
from ..runtime_context import expand_user
from ..service.model_ownership import model_path_keys, real_model_path
from ..service.model_runtime_helpers import (
    claim_running_by_served_model,
    collect_gguf_assets,
    latest_tests_safe,
    log_dir_missing,
    log_dir_scan_error,
    maybe_autogenerate_configs,
    model_state,
    parse_plain_completion,
    read_cached_snapshot,
    read_sse_completion,
    resolve_scan_dirs,
    runtime_cache_needs_probe,
)
from ..service.model_trust_policy import (
    apply_target_update,
    trust_remote_code_state,
)
from ..service.model_trust_policy import build_target as build_trust_remote_code_target
from ..service.model_trust_policy import has_custom_code as detect_custom_code
from ..service.omlx_runtime_probe import collect_omlx_state

_LOG = logging.getLogger("local_llm.runtime")

ASSET_SCAN_VERSION = 6

SSE_DEADLINE = 120


def _norm(p):
    return os.path.normpath(expand_user(p)) if p else None


class ModelRuntimeService:
    def __init__(
        self,
        *,
        fs: AssetFilesystemPort,
        serve: ServeConfigPort,
        snapshot: InferenceSnapshotPort,
        generation: RuntimeGenerationPort,
        hardware: HardwareProfilePort,
        fit: FitCalculatorPort,
        paths: ModelPathsPort,
        log: ModelDetailLogPort,
        gpu: GpuProbePort,
        db: ModelRepositoryPort,
        http: LocalInferenceHttpPort,
        model_info: dict,
        runtime_interval: int,
        model_key,
        config_generator: ServeConfigGeneratorPort | None = None,
        rescan_coordinator: RescanCoordinator | None = None,
        download_tasks=None,
        gguf: GgufReaderPort | None = None,
        code_digest: ModelCodeDigestPort | None = None,
        probe_gate=None,
    ) -> None:
        self._fs = fs
        self._serve = serve
        self._snap = snapshot
        self._gen = generation
        self._hw = hardware
        self._fit = fit
        self._paths = paths
        self._log = log
        self._gpu = gpu
        self._db = db
        self._http = http
        self._model_info = model_info
        self._runtime_interval = runtime_interval
        self._model_key = model_key
        self._assets_lock = threading.Lock()
        self._arch_cache = LocalArchCache()
        self._fallback_lock = threading.Lock()
        self._fallback_assets: dict | None = None
        self._fallback_meta: dict | None = None
        self._fallback_runtime: dict | None = None
        self._config_gen = config_generator
        self._autogen_attempted: set[str] = set()
        self._last_test_excerpt: tuple[str, int, str] | None = None
        self._download_tasks = download_tasks
        self._gguf = gguf
        self._code_digest = code_digest
        self._probe_gate = probe_gate
        self._coordinator = (
            rescan_coordinator
            if rescan_coordinator is not None
            else RescanCoordinator()
        )
        self._coordinator.bind(self.run_rescan_sync)

    def _expected_engine(self, name, fmt, path=None):
        info = self._model_info.get(name, {})
        if info.get("engine"):
            return info["engine"]
        if path:
            cfg = self._serve.config_for_model(path)
            engine = (self._serve.specs().get(cfg) or {}).get("engine") if cfg else None
            if engine:
                return engine
        if re.search(r"oQ\d*e-mtp$", name):
            return "omlx"
        if fmt == "GGUF":
            return "llama.cpp"
        return "mlx"

    def _asset_entries(self):
        out, errs, seen = [], [], set()
        for root in resolve_scan_dirs(self._paths):
            try:
                models = self._paths.models_under(root)
            except FileNotFoundError:
                log_dir_missing(root)
                continue
            except OSError as e:
                log_dir_scan_error(root, e)
                errs.append(str(root))
                continue
            for name, path, kind, _layout in models:
                if name == "gguf" or name in seen:
                    continue
                seen.add(name)
                out.append(
                    (
                        name,
                        path,
                        "GGUF" if kind == "gguf" else "MLX safetensors",
                        self._fs.mtime(path),
                    )
                )
        collect_gguf_assets(self._paths, self._fs, out, seen)
        return out, (Message("scan.unreadable", paths=", ".join(errs)) if errs else None)

    def _supports_thinking(self, path):
        return "enable_thinking" in self._fs.read_text(
            os.path.join(path, "chat_template.jinja")
        )

    def _asset_config(self, name, path):
        info = self._model_info.get(name, {})
        specs = self._serve.specs()
        cfg = (
            info["config"]
            if info.get("config") in specs
            else self._serve.config_for_model(path)
        )
        return cfg, self._serve.port_for(cfg)

    @staticmethod
    def _asset_role(name, layers, median, draft_paths, path, fmt=None):
        if fmt == "GGUF":
            return "needs_llamacpp"
        low = name.lower()
        if re.search(r"\boq\d|-oq|omlx|mtp", low):
            return "needs_omlx"
        if re.search(r"draft|dflash", low) or _norm(path) in draft_paths:
            return "draft"
        if layers and median and layers * 2 < median:
            return "draft"
        return "main"

    @staticmethod
    def _config_summary(cfg):
        return config_summary_from_cfg(cfg)

    def _asset_facts(self, name, path, fmt, mtime):
        info = self._model_info.get(name, {})
        summary, layers, bits, thinking = {}, None, None, False
        cfg: dict | None = None
        if not self._fs.is_dir(path):
            nbytes = self._fs.getsize(path)
            size_human = self._hw.human_size(nbytes) if nbytes is not None else "?"
            files = shards = 1
        else:
            size_human, nbytes = self._fs.du_size(path)
            files, shards = self._fs.walk_file_count(path)
            cfg = known_facts(self._fs.read_json(os.path.join(path, "config.json")))
            summary = self._config_summary(cfg)
            if detect_custom_code(self._fs, path, cfg):
                summary["custom_code_detected"] = True
            thinking = self._supports_thinking(path)
        bits, layers, quant_label = extract_asset_arch_facts(
            fs=self._fs,
            gguf=self._gguf,
            arch_cache=self._arch_cache,
            name=name,
            path=path,
            fmt=fmt,
            mtime=mtime,
            cfg=cfg,
            shards=shards,
            summary=summary,
            log=_LOG,
        )
        if quant_label is None and (not self._fs.is_dir(path) or not shards):
            mm = re.search(r"(UD-)?I?Q\d[\w]*", name)
            quant_label = mm.group(0) if mm else None
        expected = self._expected_engine(name, fmt, path)
        return {
            "name": name,
            "path": path,
            "size_bytes": nbytes,
            "size_human": size_human,
            "format": fmt,
            "quant_bits": bits,
            "quant_label": quant_label,
            "model_type": summary.get("model_type"),
            "layers": layers,
            "shards": shards,
            "files": files,
            "supports_thinking": thinking,
            "engines_supported": info.get("engines") or [expected],
            "role": None,
            "config": None,
            "port": None,
            "usage_note": info.get("usage"),
            "accel": info.get("accel")
            or (
                "mtp"
                if name.endswith("-mtp")
                else "draft"
                if "DFlash" in name
                else "none"
            ),
            "config_summary": summary,
            "expected_engine": expected,
            "scan_version": ASSET_SCAN_VERSION,
            "dir_mtime": mtime,
            "scanned_at": int(time.time()),
        }

    def _assets(self, force=False, *, _skip_autogen=False):
        with self._assets_lock:
            if force and not _skip_autogen:
                self._autogen_attempted.clear()
            entries, err = self._asset_entries()
            cached = {} if force else (self._db.get_assets() or {})
            rows, dirty = {}, []
            for name, path, fmt, mtime in entries:
                old = cached.get(name)
                stale = (
                    force
                    or old is None
                    or old.get("format") != fmt
                    or self._db.assets_stale(name, mtime, path, ASSET_SCAN_VERSION)
                )
                rows[name] = (
                    self._asset_facts(name, path, fmt, mtime) if stale else dict(old)
                )
                if stale:
                    dirty.append(name)
            counts = sorted(r["layers"] for r in rows.values() if r.get("layers"))
            median = counts[len(counts) // 2] if counts else 0
            drafts = {
                _norm(sp.get("draft"))
                for sp in self._serve.specs().values()
                if sp.get("draft")
            }
            for name, row in rows.items():
                role = self._asset_role(
                    name,
                    row.get("layers"),
                    median,
                    drafts,
                    row["path"],
                    row.get("format"),
                )
                cfg, port = self._asset_config(name, row["path"])
                if (row.get("role"), row.get("config"), row.get("port")) != (
                    role,
                    cfg,
                    port,
                ):
                    row["role"], row["config"], row["port"] = role, cfg, port
                    if name not in dirty:
                        dirty.append(name)
            if not _skip_autogen:
                maybe_autogenerate_configs(
                    rows,
                    dirty,
                    attempted=self._autogen_attempted,
                    config_gen=self._config_gen,
                    startup_dirs=lambda: resolve_scan_dirs(self._paths),
                    lookup_config=self._asset_config,
                    norm_path=_norm,
                )
            if dirty:
                self._db.upsert_assets([rows[n] for n in dirty])
            if rows:
                self._db.prune_assets(list(rows))
            scanned = [
                r.get("scanned_at") for r in rows.values() if r.get("scanned_at")
            ]
            return rows, {
                "count": len(rows),
                "rescanned": len(dirty),
                "error": err,
                "scanned_at": max(scanned) if scanned else None,
            }

    def _is_downloading(self, path, fmt):
        return self._fs.has_download_marker(path, fmt)

    def _runtime_rows(self, assets, snap=None):
        procs = self._snap.processes()
        snap = self._snap.tcp_snapshot(force=True) if snap is None else snap
        by_path = {}
        for pr in procs:
            for p in model_path_keys(pr.get("model")):
                if p not in by_path:
                    by_path[p] = {**pr, "role": "main"}
        for pr in procs:
            for p in model_path_keys(pr.get("draft")):
                if p not in by_path:
                    by_path[p] = {**pr, "role": "draft"}
        by_pid = {pr["pid"]: pr for pr in procs if pr.get("pid") is not None}
        omlx_active, omlx_auth_ports = collect_omlx_state(
            assets=assets,
            procs=procs,
            snap=snap,
            by_pid=by_pid,
            port_snapshot=self._snap,
            http=self._http,
        )
        specs = self._serve.specs()
        stats = self._snap.proc_stats([pr["pid"] for pr in procs])
        served_cache: dict[int, list[str]] = {}
        now = int(time.time())
        rows = []
        for name, a in assets.items():
            asset_keys = model_path_keys(a["path"])
            asset_real = real_model_path(a["path"])
            running = next((by_path[k] for k in asset_keys if k in by_path), None)
            omlx_loading = False
            cfg_name = a.get("config")
            spec = specs.get(cfg_name) if cfg_name else None
            if running is None:
                cand_keys = [
                    k
                    for k in (
                        _norm(a["path"]),
                        spec.get("model_id") if isinstance(spec, dict) else None,
                        os.path.basename(a["path"]),
                        a["name"],
                    )
                    if k
                ]
                for key in cand_keys:
                    hit = omlx_active.get(key)
                    if hit is not None:
                        running, omlx_state = hit
                        omlx_loading = omlx_state == "loading"
                        break
            configured_port = int(a["port"]) if a.get("port") else None
            if running is None:
                candidate_ports = []
                if configured_port is not None:
                    candidate_ports.append(configured_port)
                for pr in procs:
                    raw_port = pr.get("port")
                    if str(raw_port).isdigit():
                        port_num = int(raw_port)
                        if port_num not in candidate_ports:
                            candidate_ports.append(port_num)
                running = claim_running_by_served_model(
                    a,
                    spec,
                    candidate_ports,
                    http=self._http,
                    snap=snap,
                    port_snapshot=self._snap,
                    by_pid=by_pid,
                    omlx_auth_ports=omlx_auth_ports,
                    served_cache=served_cache,
                )
            if running is None and configured_port is not None:
                if not omlx_auth_ports.get(configured_port, False):
                    for pid in self._snap.port_pids(configured_port, snap):
                        candidate = by_pid.get(pid)
                        if candidate is None or candidate.get("engine") == "omlx":
                            continue
                        candidate_model = real_model_path(candidate.get("model"))
                        candidate_draft = real_model_path(candidate.get("draft"))
                        if asset_real and candidate_model == asset_real:
                            running = {**candidate, "role": "main"}
                            break
                        if asset_real and candidate_draft == asset_real:
                            running = {**candidate, "role": "draft"}
                            break
            port = (
                int(running["port"])
                if running and (running.get("port") or "").isdigit()
                else configured_port
                if running
                else None
            )
            if omlx_loading:
                listening = False
            else:
                listening = self._snap.port_listening(port, snap) if running else None
            st = (stats.get(running["pid"]) or {}) if running else {}
            downloading = self._is_downloading(a["path"], a["format"])
            rows.append(
                {
                    "name": name,
                    "state": model_state(downloading, running, listening),
                    "pid": running["pid"] if running else None,
                    "port": port,
                    "engine": running.get("engine") if running else None,
                    "role": running.get("role") if running else None,
                    "listening": listening,
                    "rss_mb": st.get("rss_mb"),
                    "cpu_pct": st.get("cpu_pct"),
                    "started_at": st.get("started_at"),
                    "downloading": downloading,
                    "updated_at": now,
                }
            )
        return rows, procs, stats

    def _refresh_runtime(self, assets=None, snap=None):
        if assets is None:
            assets, _meta = self._assets()
        rows, procs, stats = self._runtime_rows(assets, snap)
        self._db.upsert_runtime_if_changed(rows)
        return {r["name"]: r for r in rows}, procs, stats

    def _runtime_for_read(self, assets, rt, probe_missing, probe_assets=None):
        if not probe_missing or not runtime_cache_needs_probe(self._snap, assets, rt):
            return rt, "db"
        try:
            gate = self._probe_gate
            target = assets if probe_assets is None else probe_assets
            if gate is None:
                return self.refresh_runtime(target), "live"
            return gate(lambda: self.refresh_runtime(target)), "live"
        except Exception as exc:  # noqa: BLE001 failed load probe keeps cached rows
            _LOG.warning("runtime_load_probe_failed error=%s", type(exc).__name__)
            return rt, "db"

    def refresh_runtime(self, assets=None, snap=None):
        return self._refresh_runtime(assets, snap)[0]

    def refresh_runtime_full(self, assets=None, snap=None):
        return self._refresh_runtime(assets, snap)

    def rows_by_config(self, force=False):
        assets, _meta = self._assets()
        if force:
            rt = self.refresh_runtime(assets)
        else:
            rt, _source = self._runtime_for_read(
                assets, self._db.get_model_runtime() or {}, True
            )
        return {
            a["config"]: rt.get(name) for name, a in assets.items() if a.get("config")
        }

    def _global_last_test_safe(self):
        fn = getattr(self._db, "last_test_result", None)
        if not callable(fn):
            return None
        try:
            row = fn()
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(row, dict):
            return row
        cached = self._last_test_excerpt
        if (
            cached
            and row.get("ok")
            and row.get("reply_excerpt") is None
            and row.get("model") == cached[0]
            and row.get("ts") is not None
            and abs(int(row["ts"]) - cached[1]) <= 2
        ):
            out = dict(row)
            out["reply_excerpt"] = cached[2]
            return out
        return row

    def _compose_model(
        self,
        a,
        rt,
        now,
        *,
        download_progress=None,
        last_test=None,
        specs=None,
        trusted_map=None,
        layers=None,
        kv_heads=None,
        ctx_max=None,
        fit_projection=None,
    ):
        if specs is None:
            specs = self._serve.specs()
        spec = specs.get(a.get("config")) if a.get("config") else None
        spec_engine = spec.get("engine") if isinstance(spec, dict) else None
        expected = (
            spec_engine
            or self._expected_engine(a["name"], a["format"], a.get("path"))
            or a.get("expected_engine")
        )
        runtime_generation = (
            self._gen.model_generation(a["config"], rt or {})
            if a.get("config")
            else None
        )
        if trusted_map is None:
            trusted_map = self._db.get_trust_remote_code_map() or {}
        trc_enabled, trc_supported, trc_reason = trust_remote_code_state(
            a,
            specs=specs,
            trusted_map=trusted_map,
            expected=expected,
            code_digest=self._code_digest,
        )
        return compose_model_row(
            a,
            rt,
            now,
            info=self._model_info.get(a["name"], {}),
            expected_engine=expected,
            machine_fit=self._fit.machine_fit(a.get("size_bytes")),
            runtime_generation=runtime_generation,
            home=self._paths.home(),
            download_progress=download_progress,
            last_test=last_test,
            trust_remote_code=trc_enabled,
            trust_remote_code_supported=trc_supported,
            trust_remote_code_unsupported_reason=trc_reason,
            layers=layers,
            kv_heads=kv_heads,
            ctx_max=ctx_max,
            fit_projection=fit_projection,
        )

    def run_rescan_sync(self) -> None:
        """Regenerate models.json, rescan static assets, and sample runtime states."""
        gen_exc: Exception | None = None
        if self._config_gen is not None:
            try:
                self._config_gen.generate(
                    models_dirs=resolve_scan_dirs(self._paths), force=True
                )
            except Exception as exc:  # noqa: BLE001 - still refresh assets even if config fails
                gen_exc = exc
                _LOG.warning(
                    "rescan_config_generate_failed error=%s", type(exc).__name__
                )
        assets, meta = self._assets(force=True, _skip_autogen=True)
        rt = self.refresh_runtime(assets)
        if not self._db.available():
            with self._fallback_lock:
                self._fallback_assets = {k: dict(v) for k, v in assets.items()}
                self._fallback_meta = dict(meta)
                self._fallback_runtime = {k: dict(v) for k, v in rt.items()}
        if gen_exc is not None:
            raise gen_exc

    def rescan_sync(self) -> dict[str, object]:
        """Run or join the shared single-flight rescan and wait for completion."""
        return self._coordinator.trigger(self.run_rescan_sync, wait=True)

    def _compose_models_response(self, assets, rt, meta, source, now, *, rescan=None):
        latest_tests = latest_tests_safe(self._db, list(assets.keys()))
        active_downloads = active_downloads_by_path(self._download_tasks)
        specs = self._serve.specs()
        trusted_map = self._db.get_trust_remote_code_map() or {}
        models = [
            self._compose_model(
                a,
                rt.get(name),
                now,
                download_progress=download_progress_for(
                    a.get("path"), active_downloads
                ),
                last_test=latest_tests.get(name),
                specs=specs,
                trusted_map=trusted_map,
            )
            for name, a in assets.items()
        ]
        ages = [
            m["state_age_seconds"] for m in models if m["state_age_seconds"] is not None
        ]
        stamps = [m["state_updated_at"] for m in models if m["state_updated_at"]]
        if rescan is None:
            rescan = self._coordinator.status()
        gl = self._hw.gpu_limit()
        gpu_supported = isinstance(gl, dict) and bool(gl.get("supported"))
        return {
            "models": models,
            "count": len(models),
            **fields("error", meta.get("error")),
            "gpu_limit_bytes": gl.get("bytes") if gpu_supported else None,
            "gpu_limit_human": gl.get("human") if gpu_supported else None,
            "fleet_runtime_generation": self._gen.fleet_generation(
                {
                    a["config"]: rt.get(name)
                    for name, a in assets.items()
                    if a.get("config")
                }
            ),
            "source": source,
            "db_available": self._db.available(),
            "assets_rescanned": meta.get("rescanned"),
            "assets_scanned_at": meta.get("scanned_at"),
            "state_updated_at": min(stamps) if stamps else None,
            "state_age_seconds": max(ages) if ages else None,
            "state_interval": self._runtime_interval,
            "now": round(now),
            "last_test": self._global_last_test_safe(),
            "refreshing": rescan.get("state") == "running",
            "rescan": rescan,
        }

    def _read_cached_snapshot(self, err_override=None):
        return read_cached_snapshot(
            self._db,
            self._fallback_lock,
            self._fallback_assets,
            self._fallback_runtime,
            self._fallback_meta,
            err_override,
        )

    def api_models(self, refresh=False, probe_missing=False):
        if refresh:
            rescan = self._coordinator.trigger(self.run_rescan_sync, wait=False)
            assets, rt, meta, source = self._read_cached_snapshot(rescan.get("error"))
            return self._compose_models_response(assets, rt, meta, source, time.time(), rescan=rescan)

        rescan = self._coordinator.status()
        if rescan.get("state") == "running":
            assets, rt, meta, source = self._read_cached_snapshot()
            return self._compose_models_response(assets, rt, meta, source, time.time(), rescan=rescan)

        assets, meta = self._assets(force=False)
        now = time.time()
        if not assets and meta.get("error"):
            rescan = self._coordinator.status()
            gl = self._hw.gpu_limit()
            gpu_supported = isinstance(gl, dict) and bool(gl.get("supported"))
            return {
                "models": [],
                "count": 0,
                **fields("error", meta["error"]),
                "gpu_limit_bytes": gl.get("bytes") if gpu_supported else None,
                "gpu_limit_human": gl.get("human") if gpu_supported else None,
                "source": "live",
                "db_available": self._db.available(),
                "last_test": self._global_last_test_safe(),
                "refreshing": rescan.get("state") == "running",
                "rescan": rescan,
            }
        rt, source = self._runtime_for_read(
            assets, self._db.get_model_runtime() or {}, probe_missing
        )
        return self._compose_models_response(assets, rt, meta, source, now)

    def api_model_detail(self, name, refresh=False, probe_missing=False):
        assets, _meta = self._assets(force=refresh)
        a = assets.get(name)
        if not a:
            return None
        if refresh:
            rt = self.refresh_runtime(assets).get(name)
            live_source = True
        else:
            rt = (self._db.get_model_runtime([name]) or {}).get(name)
            loaded, source = self._runtime_for_read(
                {name: a},
                {name: rt} if rt is not None else {},
                probe_missing,
                probe_assets=assets,
            )
            rt = loaded.get(name)
            live_source = source == "live"
        latest_tests = latest_tests_safe(self._db, [name])
        active_downloads = active_downloads_by_path(self._download_tasks)
        layers, kv_heads, ctx_max, fit_projection = detail_fit_fields(
            self._fs,
            self._gguf,
            self._fit,
            self._hw,
            self._arch_cache,
            a,
            refresh=refresh,
            log=_LOG,
        )
        d = self._compose_model(
            a,
            rt,
            time.time(),
            download_progress=download_progress_for(a.get("path"), active_downloads),
            last_test=latest_tests.get(name),
            layers=layers,
            kv_heads=kv_heads,
            ctx_max=ctx_max,
            fit_projection=fit_projection,
        )
        d["source"] = "live" if live_source else "db"
        d["files"] = a.get("files")
        d["config_summary"] = a.get("config_summary") or {}
        d["live"] = None
        if d["running"]:
            snap = self._snap.tcp_snapshot()
            port = d["running"].get("port")
            d["live"] = {
                "gpu_util": self._gpu.gpu_pct(),
                "connections": None
                if (port is None or snap.get("error"))
                else snap["established"].get(str(port), 0),
                "measured_at": round(time.time()),
            }
        log_path, note = self._log.find_log(d)
        d["log_file"] = os.path.basename(log_path) if log_path else None
        d.update(fields("log_note", note))
        d["log"] = self._log.tail(log_path, 100) if log_path else ""
        d["requests"] = self._log.recent_requests(log_path) if log_path else []
        return d

    def _model_test(self, config):
        spec = self._serve.specs().get(config) or {}
        port = spec.get("port")
        base = {
            "ok": False,
            "config": config,
            "port": port,
            "model": None,
            "http_status": None,
            "latency_ms": None,
            "ttft_ms": None,
            "tok_s": None,
            "reply_excerpt": None,
        }
        if not port:
            return 400, {**base, **say("error", "test.no_port", config=config)}
        if self._snap.port_listening(port) is False:
            return 200, {
                **base,
                **say("error", "test.not_listening", port=port),
            }
        model = (
            spec.get("model_id")
            or spec.get("model")
            or self._snap.served_model_id(port)
        )
        if not model:
            return 200, {
                **base,
                **say("error", "test.no_model_id"),
            }
        base["model"] = model
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": "Count from 1 to 60. Output only the numbers, separated by spaces.",
                }
            ],
            "max_tokens": 64,
            "temperature": 0,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        url = f"http://127.0.0.1:{port}/v1/chat/completions"
        t0 = time.monotonic()
        try:
            status, ttft, reply, think, done = self._read_sse(url, payload, t0)
        except LocalInferenceHttpError as e:
            return 200, {
                **base,
                "http_status": e.status,
                "latency_ms": round((time.monotonic() - t0) * 1000),
                **say("error", "test.http_status", status=e.status, detail=redact_line(e.detail)),
            }
        except Exception as e:  # noqa: BLE001
            return 200, {
                **base,
                "latency_ms": round((time.monotonic() - t0) * 1000),
                **say("error", "test.failed", detail=redact_line(f"{type(e).__name__}: {e}")),
            }
        latency = time.monotonic() - t0
        if not reply and not think and not done:
            ok2, r2, d2 = self._parse_plain_completion(url, payload)
            if ok2:
                reply, done, ttft = r2, d2, None
        if not reply and not think and not done:
            return 200, {
                **base,
                "http_status": status,
                "latency_ms": round(latency * 1000),
                "ttft_ms": None if ttft is None else round(ttft * 1000),
                **say("error", "test.empty_answer"),
            }
        if not reply and think:
            reply = think[:200]
        gen = latency - ttft if ttft is not None else latency
        return 200, {
            **base,
            "ok": True,
            "http_status": status,
            "latency_ms": round(latency * 1000),
            "ttft_ms": None if ttft is None else round(ttft * 1000),
            "tok_s": round(done / gen, 1) if done and done >= 8 and gen > 0 else None,
            "completion_tokens": done,
            "reply_excerpt": " ".join(reply.split())[:120],
            **say("error", None),
        }

    def _parse_plain_completion(self, url, payload):
        return parse_plain_completion(self._http, url, payload)

    def _read_sse(self, url, payload, t0):
        return read_sse_completion(
            self._http, url, payload, t0, deadline_s=SSE_DEADLINE
        )

    def probe(self, config):
        return self._model_test(config)

    def api_model_test(self, config):
        code, body = self._model_test(config)
        tested_at = time.time()
        model_name = self._model_key(body.get("model"))
        self._db.record_model_test(tested_at, config, body, model=model_name)
        excerpt = body.get("reply_excerpt")
        if body.get("ok") and model_name and isinstance(excerpt, str) and excerpt:
            self._last_test_excerpt = (model_name, int(tested_at), excerpt)
        return code, body

    def resolve_trust_remote_code_target(self, name: str) -> dict | None:
        """Resolve one scanned model asset and its trust_remote_code isolation policy."""
        assets, _meta = self._assets(force=False)
        return build_trust_remote_code_target(
            name,
            assets=assets,
            specs=self._serve.specs(),
            trusted_map=self._db.get_trust_remote_code_map() or {},
            expected_engine_fn=self._expected_engine,
            code_digest=self._code_digest,
        )

    def apply_trust_remote_code(self, name: str, *, enabled: bool) -> dict | None:
        """Persist single-model opt-in/revocation and synchronously regenerate configs."""
        target = self.resolve_trust_remote_code_target(name)
        if target is None:
            return None
        return apply_target_update(
            target,
            enabled=bool(enabled),
            db=self._db,
            code_digest=self._code_digest,
            config_gen=self._config_gen,
            startup_dirs=resolve_scan_dirs(self._paths),
            refresh_detail=lambda target_name: self.api_model_detail(
                target_name, refresh=True
            ),
            log=_LOG,
        )
