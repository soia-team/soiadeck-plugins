from __future__ import annotations

from ..read_models.fit_projection import build_fit_projection

ARCH_CACHE_MAX = 200


class MarketArchService:
    def __init__(self, *, hardware, fit, gguf, market_http):
        self._hw = hardware
        self._fit = fit
        self._gguf = gguf
        self._http = market_http
        self._cache = {}

    @property
    def cache(self):
        return self._cache

    def weight_pick(self, variants, arch):
        rows = []
        for name in sorted(variants, key=lambda k: variants[k]["bytes"]):
            b = variants[name]["bytes"]
            need = (
                self._fit.need_bytes(b, arch, self._fit.default_ctx) if arch else None
            )
            limit = self._hw.gpu_limit()["bytes"]
            pct = round(need / limit * 100) if need and limit else None
            rows.append(
                {
                    "file": variants[name]["head"],
                    "bytes": b,
                    "human": self._hw.human_size(b) if b else None,
                    "pct": pct,
                    "fit": self._fit.label(pct) if pct is not None else None,
                }
            )
        ok = [
            r for r in rows if r["pct"] is not None and r["pct"] < self._fit.comfort_pct
        ]
        pick = (ok[-1] if ok else rows[0]) if rows else None
        if pick:
            pick["picked"] = True
        return pick, rows

    def arch(self, rid, source, files):
        key = (source, rid)
        if key in self._cache:
            return self._cache[key]
        info = {
            "arch": None,
            "basis": "size-only",
            "note": None,
            "weight_bytes": None,
            "weight_file": None,
            "variants": None,
        }
        variants = self._gguf.gguf_variants(files or [])
        try:
            if variants:
                small = min(variants, key=lambda k: variants[k]["bytes"])
                v = variants[small]
                buf, nread = self._gguf.gguf_head_fetch(
                    self._gguf.file_url(rid, source, v["head"])
                )
                kv, used = self._gguf.gguf_kv(buf)
                arch = self._gguf.arch_from_gguf_kv(kv)
                pick, rows = self.weight_pick(variants, arch)
                info["variants"] = rows
                info["weight_file"] = pick["file"] if pick else v["head"]
                info["weight_bytes"] = (pick["bytes"] if pick else v["bytes"]) or None
                if arch:
                    info.update(arch=arch, basis="gguf-header")
                    info["note"] = (
                        f"架构参数读自 {v['head']} 的 GGUF 文件头"
                        f"（Range 取 {nread} 字节，解析用掉 {used} 字节）"
                        + (
                            f"；仓库有 {len(rows)} 个量化档，内存按 "
                            f"{info['weight_file']} 这一档算"
                            if len(rows) > 1
                            else ""
                        )
                    )
                else:
                    info["note"] = (
                        f"GGUF 文件头里没有完整架构字段"
                        f"（Range 取 {nread} 字节，解析用掉 {used} 字节）"
                    )
            else:
                arch = self._gguf.arch_from_config(
                    self._http.http_json(self._gguf.config_json_url(rid, source))
                )
                if arch:
                    info.update(
                        arch=arch,
                        basis="mlx-config",
                        note="架构参数读自仓库 config.json",
                    )
                else:
                    info["note"] = "config.json 里没有完整架构字段"
        except Exception as e:  # noqa: BLE001
            info["note"] = f"架构参数取不到（{self._http.market_err_text(e)}）"
        if len(self._cache) >= ARCH_CACHE_MAX:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = info
        return info

    def fit_detail(self, d):
        weight = d.get("weight_bytes") or d.get("total_bytes")
        info = self.arch(
            d.get("id") or "", d.get("source") or "hf", d.get("files") or []
        )
        weight = info.get("weight_bytes") or weight
        out = build_fit_projection(
            fit=self._fit,
            hw=self._hw,
            weight=weight,
            arch=info["arch"],
            basis=info["basis"],
            note=info["note"],
        )
        out["gguf_variants"] = info.get("variants")
        out["weight_file"] = info.get("weight_file")
        out["weight_basis_bytes"] = weight
        return out
