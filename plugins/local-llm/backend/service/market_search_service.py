from __future__ import annotations

import re
import threading
import time

from ..domain.market_tasks import MARKET_DEFAULT_TASKS
from ..dto.market_search_response import MarketSearchResponse
from ..read_models.engine_row import hw_is_apple_silicon
from ..read_models.market_row import from_cache_row, page_url

MARKET_MERGE_FETCH_CAP = 300

_VENDOR_CONVERT_HINT = re.compile(
    r"-(mlx|gguf|awq|gptq|\d+bit|q\d[_-]?[a-z0-9]*)\b", re.I
)


def vendor_kind(slug, names, org_type=None):
    hit = sum(1 for n in (names or []) if _VENDOR_CONVERT_HINT.search(n or ""))
    if names and hit >= max(2, len(names) * 0.6):
        return "convert", f"{hit}/{len(names)} 个模型名带量化/格式后缀"
    if org_type:
        return "community", f"魔搭组织 Type={org_type}（未验证含义）"
    return "community", "没有可判的特征"


class MarketSearchService:
    def __init__(
        self, *, hf, ms, repository, cache, dirs, hardware, fit, market_http, arch=None
    ):
        self._hf = hf
        self._ms = ms
        self._repo = repository
        self._cache = cache
        self._dirs = dirs
        self._hw = hardware
        self._fit = fit
        self._http = market_http
        self._arch = arch

    def _cached_arch(self, rid, sources):
        if self._arch is None:
            return None, None
        cache = self._arch.cache
        for sid in sources or ():
            info = cache.get((sid, rid))
            if info and info.get("arch"):
                return info["arch"], info.get("basis")
        return None, None

    def _build_machine_fit(self, size_bytes, *, arch=None, basis=None):
        if not size_bytes:
            return None
        if isinstance(arch, dict) and arch:
            curve_res = self._fit.curve(size_bytes, arch)
            if isinstance(curve_res, tuple) and len(curve_res) == 3:
                curve, max_ctx, max_ctx_limit = curve_res
            elif isinstance(curve_res, tuple) and len(curve_res) == 2:
                curve, max_ctx = curve_res
                max_ctx_limit = None
            else:
                curve, max_ctx, max_ctx_limit = None, None, None
            if curve:
                row = next((r for r in curve if r.get("default")), curve[0])
                limit = self._hw.gpu_limit()
                used_basis = basis or "mlx-config"
                cap_label = (
                    "GPU 可用上限"
                    if limit.get("memory_kind") == "unified"
                    else "可用内存/显存估算上限"
                )
                cap_short = (
                    "可用" if limit.get("memory_kind") == "unified" else "估算上限"
                )
                return {
                    "label": row["fit"],
                    "pct": row["pct"],
                    "basis": used_basis,
                    "ctx": row["ctx"],
                    "need_bytes": row.get("need_bytes"),
                    "need_human": row.get("need_human"),
                    "note": (
                        f"{row['label']} 上下文下约需 {row['need_human']}，占{cap_label}"
                        f" {row['pct']}%（{cap_short} {limit['human']}；权重+KV cache+激活+800M 框架开销）"
                    ),
                    "fit_curve": curve,
                    "max_ctx": max_ctx,
                    "max_ctx_human": self._fit.max_ctx_human(max_ctx),
                    "max_ctx_limit": max_ctx_limit,
                    "arch": arch,
                    "gpu_limit_bytes": limit.get("bytes"),
                    "gpu_limit_human": limit.get("human"),
                }
        rough = self._fit.machine_fit(size_bytes)
        if rough is None:
            return None
        return dict(rough, need_human=None, fit_curve=None, arch=None)

    def merge(self, rows_by_source, sort):
        by_id = {}
        for sid, rows in rows_by_source.items():
            for r in rows:
                d = by_id.setdefault(r["id"], {"sources": []})
                d[sid] = r
                if sid not in d["sources"]:
                    d["sources"].append(sid)
        out = []
        for rid, d in by_id.items():
            base = dict(d.get("hf") or d.get("ms"))
            arch = base.pop("_arch", None)
            arch_basis = base.pop("_arch_basis", None)
            if d.get("ms") and d.get("hf"):
                ms_row = d["ms"]
                for k in (
                    "downloads",
                    "likes",
                    "last_modified",
                    "license",
                    "private",
                    "quant_bits",
                ):
                    if base.get(k) is None:
                        base[k] = ms_row.get(k)
                if not arch and ms_row.get("_arch"):
                    arch = ms_row.get("_arch")
                    arch_basis = ms_row.get("_arch_basis")
            if not arch:
                arch, arch_basis = self._cached_arch(rid, d["sources"])
            base.setdefault("private", None)
            base.setdefault("license", None)
            base["sources"] = d["sources"]
            base["page_urls"] = {sid: page_url(rid, sid) for sid in d["sources"]}
            base["size_human"] = (
                self._hw.human_size(base["size_bytes"])
                if base.get("size_bytes")
                else None
            )
            base["machine_fit"] = self._build_machine_fit(
                base.get("size_bytes"), arch=arch, basis=arch_basis
            )
            base["installed"] = self._dirs.installed(rid)
            out.append(base)
        if sort != "trending":

            def _key(r):
                if sort == "downloads":
                    return r.get("downloads") or 0
                if sort == "likes":
                    return r.get("likes") or 0
                return r.get("last_modified") or ""

            out.sort(key=_key, reverse=True)
        return out

    @staticmethod
    def local_filter(rows, quant, fit):
        if not quant and not fit:
            return rows, 0
        kept = []
        for r in rows:
            if quant and r.get("quant_bits") != quant:
                continue
            if fit and ((r.get("machine_fit") or {}).get("label") != fit):
                continue
            kept.append(r)
        return kept, len(rows) - len(kept)

    def from_cache(self, req):
        if req.q:
            return None
        if not self._repo.available():
            return None
        rows = self._repo.list_models(
            source=None if req.source == "all" else req.source,
            fmt=None if req.fmt == "all" else req.fmt,
            task=req.task or None,
            quant_bits=int(req.quant) if req.quant else None,
            fit=req.fit or None,
            sort=req.sort,
            limit=req.limit,
            offset=(req.page - 1) * req.limit,
        )
        if rows is None:
            return None
        if not rows or any(r.get("stale") for r in rows):
            return None
        if len(rows) < max(1, int(req.limit * 0.8)):
            return None
        if any(r.get("fit_stale") and r.get("size_bytes") for r in rows):
            return None

        oldest = max((r.get("age_s") or 0) for r in rows)
        models = [
            from_cache_row(
                r,
                human_size=self._hw.human_size,
                installed=self._dirs.installed,
                fit_row=(
                    self._build_machine_fit(
                        r.get("size_bytes"),
                        arch=r.get("arch"),
                        basis=r.get("basis"),
                    )
                    if r.get("size_bytes")
                    else None
                ),
            )
            for r in rows
            if hw_is_apple_silicon(self._hw) or (r.get("format") or "").upper() != "MLX"
        ]
        if not models:
            return None
        return MarketSearchResponse(
            query=req.q,
            page=req.page,
            limit=req.limit,
            sources=[
                {
                    "id": "cache",
                    "name": "本地缓存",
                    "ok": True,
                    "ms": None,
                    "error": None,
                    "total": None,
                    "note": f"本地缓存，{max(1, oldest // 60)} 分钟前抓的",
                    "note_code": "cache_age",
                    "note_args": {"minutes": max(1, oldest // 60)},
                }
            ],
            has_more=len(rows) >= req.limit,
            filtered_out=0,
            from_cache=True,
            cache_age_s=oldest,
            models=models,
        )

    def remember(self, rows):
        if not rows:
            return
        try:
            flat = []
            for r in rows:
                srcs = r.get("sources") or ([r["source"]] if r.get("source") else [])
                if not srcs:
                    continue
                row = dict(r)
                row["source"] = "hf" if "hf" in srcs else srcs[0]
                mf = r.get("machine_fit") or {}
                if mf.get("label"):
                    row["fit_label"] = mf["label"]
                    row["fit_pct"] = mf.get("pct")
                    if mf.get("max_ctx") is not None:
                        row["max_ctx"] = mf.get("max_ctx")
                    if isinstance(mf.get("arch"), dict) and mf.get("arch"):
                        row["arch"] = mf["arch"]
                        if mf.get("basis"):
                            row["basis"] = mf["basis"]
                flat.append(row)
            if not flat:
                return
            self._repo.upsert_models(flat)
            by_org = {}
            for r in flat:
                src, rid = r.get("source"), r.get("id") or r.get("repo_id") or ""
                slug = (r.get("author") or rid.split("/")[0] or "").strip()
                if src and slug:
                    by_org.setdefault((src, slug), []).append(r.get("name") or rid)
            for (src, slug), names in by_org.items():
                kind, basis = vendor_kind(slug, names)
                self._repo.upsert_vendor(src, slug, {"kind": kind, "kind_basis": basis})
        except Exception:  # noqa: BLE001
            pass

    def search(self, req):
        apple_silicon = hw_is_apple_silicon(self._hw)
        if not apple_silicon and req.fmt == "mlx":
            return MarketSearchResponse(
                query=req.q,
                page=req.page,
                limit=req.limit,
                sources=[],
                has_more=False,
                filtered_out=0,
                models=[],
            ).to_wire()

        key = req.cache_key
        hit = self._cache.get(key)
        if hit is not None:
            return hit

        #
        #
        local = self.from_cache(req)
        if local is not None:
            wire = local.to_wire()
            self._cache.put(key, wire)
            return wire

        results, lock = {}, threading.Lock()

        def probe(sid, fn):
            t0 = time.time()
            try:
                res = fn()
                with lock:
                    results[sid] = {
                        "ok": True,
                        "ms": int((time.time() - t0) * 1000),
                        "error": None,
                        "rows": res["rows"],
                        "total": res["total"],
                        "note": res["note"],
                        "raw": res["raw"],
                    }
            except Exception as e:  # noqa: BLE001
                with lock:
                    results[sid] = {
                        "ok": False,
                        "ms": None,
                        "error": self._http.market_err_text(e),
                        "rows": [],
                        "total": None,
                        "note": None,
                        "raw": 0,
                    }

        merged_paging = req.source == "all"
        want = req.limit * req.page if merged_paging else req.limit
        if merged_paging:
            want = min(want, MARKET_MERGE_FETCH_CAP)
        fetch_page = 1 if merged_paging else req.page

        threads = []
        if req.source in ("all", "hf"):
            t = threading.Thread(
                target=probe,
                args=(
                    "hf",
                    lambda: self._hf.search_rows(
                        req.q, req.fmt, req.sort, want, req.task, fetch_page
                    ),
                ),
                name="soiadeck-llm-market-search-hf",
                daemon=True,
            )
            t.start()
            threads.append(t)
        if req.source in ("all", "ms"):
            t = threading.Thread(
                target=probe,
                args=(
                    "ms",
                    lambda: self._ms.search_rows(
                        req.q, req.fmt, req.sort, want, req.task, fetch_page
                    ),
                ),
                name="soiadeck-llm-market-search-ms",
                daemon=True,
            )
            t.start()
            threads.append(t)
        # One deadline for all sources: the host gives the whole request 30 seconds.
        deadline = time.monotonic() + self._http.timeout + 5
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))
        attempted = ["hf", "ms"] if req.source == "all" else [req.source]
        for sid in attempted:
            if sid not in results:
                results[sid] = {
                    "ok": False,
                    "ms": None,
                    "error": f"超时（{self._http.timeout}s）",
                    "rows": [],
                    "total": None,
                    "note": None,
                    "raw": 0,
                }

        sources, has_more = [], False
        for sid, meta in (("hf", results.get("hf")), ("ms", results.get("ms"))):
            if meta is None:
                continue
            sources.append(
                {
                    "id": sid,
                    "name": "HuggingFace" if sid == "hf" else "魔搭",
                    "ok": meta["ok"],
                    "ms": meta["ms"],
                    "error": meta["error"],
                    "total": meta["total"],
                    "note": meta["note"],
                }
            )
            if meta["ok"] and meta["raw"] >= want:
                has_more = True
        ordered = {sid: results[sid]["rows"] for sid in ("hf", "ms") if sid in results}
        merged_all = self.merge(ordered, req.sort)
        if not apple_silicon:
            merged_all = [
                m for m in merged_all if (m.get("format") or "").upper() != "MLX"
            ]
        merged, filtered_out = self.local_filter(merged_all, req.quant, req.fit)
        if not req.task:
            merged = [
                m
                for m in merged
                if not m.get("task") or m.get("task") in MARKET_DEFAULT_TASKS
            ]

        if merged_paging:
            start = (req.page - 1) * req.limit
            has_more = len(merged) > start + req.limit
            models = merged[start : start + req.limit]
        else:
            models = merged

        if req.fit:
            for srow in sources:
                if srow["id"] == "ms" and srow["ok"]:
                    note = "魔搭的搜索结果不带模型大小，按适配档筛会把这一家整个排除"
                    srow["note"] = (
                        f"{srow['note']}；{note}" if srow.get("note") else note
                    )
                    srow["note_code"] = "ms_no_size"
            if req.source == "ms" and not models:
                has_more = False
        out = MarketSearchResponse(
            query=req.q,
            page=req.page,
            limit=req.limit,
            sources=sources,
            has_more=has_more,
            filtered_out=filtered_out,
            models=models,
        ).to_wire()
        self.remember(models)
        self._cache.put(key, out)
        return out
