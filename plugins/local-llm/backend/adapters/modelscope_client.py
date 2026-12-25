from __future__ import annotations

import time

from ..adapters.gguf_reader import arch_from_config
from ..adapters.market_http import http_json, modelscope_base_url
from ..messages import Message
from ..read_models.market_row import engines_for, page_url, quant_bits

_HEX_CHARS = frozenset("0123456789abcdefABCDEF")


def _normalize_sha256(value):
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if raw.lower().startswith("sha256:"):
        raw = raw[7:].strip()
    if len(raw) == 64 and all(ch in _HEX_CHARS for ch in raw):
        return raw.lower()
    return None


MS_SORT = {
    "downloads": "DownloadsCount",
    "modified": "GmtModified",
    "trending": "Default",
}


def ms_format(path, name):
    low = f"{path or ''}/{name or ''}".lower()
    if "gguf" in low:
        return "GGUF"
    if "mlx" in low:
        return "MLX"
    return None


class ModelScopeClientAdapter:
    def __init__(self, *, human_size, machine_fit):
        self._human_size = human_size
        self._machine_fit = machine_fit

    def search_rows(self, q, fmt, sort, limit, task="", page=1):
        #
        kw = q.strip()
        if fmt == "mlx":
            kw = f"{kw} MLX".strip()
        elif fmt == "gguf":
            kw = f"{kw} GGUF".strip()
        note = None
        sort_by = MS_SORT.get(sort)
        if sort_by is None:
            sort_by = "Default"
            note = Message("ms_no_likes_sort")
        body = {
            "PageSize": limit,
            "PageNumber": max(1, page),
            "SortBy": sort_by,
            "Target": "",
            "Name": kw,
            "Criterion": [],
            "SingleCriterion": [],
        }
        if task:
            body["Criterion"].append(
                {
                    "category": "tasks",
                    "predicate": "contains",
                    "values": [task],
                    "sub_values": [],
                }
            )
        d = http_json(
            f"{modelscope_base_url()}/api/v1/dolphin/models",
            method="PUT",
            payload=body,
        )
        model_box = (d.get("Data") or {}).get("Model") or {}
        rows = model_box.get("Models") or []
        total = model_box.get("TotalCount")
        if not isinstance(total, int) or total < 0:
            total = None
        out = []
        for m in rows if isinstance(rows, list) else []:
            path = (m.get("Path") or "").strip()
            name = (m.get("Name") or "").strip()
            if not path or not name:
                continue
            fmt_hit = ms_format(path, name)
            if fmt in ("mlx", "gguf") and (fmt_hit or "").lower() != fmt:
                continue
            lm = m.get("LastUpdatedTime")
            raw_lic = m.get("License") or m.get("license")
            lic = raw_lic.strip() or None if isinstance(raw_lic, str) else None
            raw_priv = next(
                (
                    m[k]
                    for k in ("Private", "IsPrivate", "private")
                    if isinstance(m.get(k), bool)
                ),
                None,
            )
            arch = arch_from_config(m.get("Config") or m.get("config"))
            row = {
                "id": f"{path}/{name}",
                "author": path,
                "name": name,
                "downloads": m.get("Downloads"),
                "likes": m.get("Likes"),
                "last_modified": (
                    time.strftime("%Y-%m-%d", time.localtime(lm))
                    if isinstance(lm, (int, float))
                    else None
                ),
                "format": fmt_hit,
                "quant_bits": quant_bits(name),
                "size_bytes": None,
                "size_basis": "unknown",
                "gated": None,
                "private": raw_priv,
                "license": lic,
                "moe": None,
                "task": None,
                "page_url": page_url(f"{path}/{name}", "ms"),
                "engines": engines_for(fmt_hit),
            }
            if arch:
                row["_arch"] = arch
                row["_arch_basis"] = "mlx-config"
            out.append(row)
        return {
            "rows": out,
            "total": total,
            "note": note,
            "raw": len(rows) if isinstance(rows, list) else 0,
        }

    def detail(self, rid, *, local_info):
        path, _, name = rid.partition("/")
        if not path or not name:
            raise ValueError(f"not an owner/name id: {rid!r}")
        d = http_json(
            f"{modelscope_base_url()}/api/v1/models/{path}/{name}/repo/files?Recursive=true"
        )
        files, total, newest = [], 0, 0
        for f in (d.get("Data") or {}).get("Files") or []:
            if f.get("Type") == "tree":
                continue
            fname = f.get("Path") or f.get("Name") or ""
            size = f.get("Size")
            if isinstance(size, int) and size >= 0:
                entry = {"name": fname, "size": size, "human": self._human_size(size)}
                sha = _normalize_sha256(f.get("Sha256") or f.get("sha256"))
                if sha:
                    entry["sha256"] = sha
                files.append(entry)
                total += size
            ts = f.get("CommittedDate")
            if isinstance(ts, (int, float)) and ts > newest:
                newest = ts
        lm = time.strftime("%Y-%m-%d", time.localtime(newest)) if newest else None
        return {
            "id": rid,
            "source": "ms",
            "gated": None,
            "private": None,
            "license": None,
            "tags": [],
            "files": files,
            "weight_bytes": total or None,
            "total_bytes": total or None,
            "local": local_info(rid),
            "size_basis": "blobs",
            "machine_fit": self._machine_fit(total) if total else None,
            "readme": None,
            "last_modified": lm,
            "downloads": None,
            "likes": None,
        }
