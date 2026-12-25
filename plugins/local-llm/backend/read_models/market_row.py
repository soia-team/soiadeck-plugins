from __future__ import annotations

import re

_QUANT_RE = re.compile(r"(\d{1,2})\s*-?\s*bit", re.I)
_GGUF_QUANT_RE = re.compile(r"(?:^|[^a-z0-9])i?q([1-8])_[0-9a-z]+(?:$|[^a-z0-9])", re.I)
_DTYPE_QUANT_RE = re.compile(
    r"(?:^|[^a-z0-9])(?:(?:mxfp|fp|int|nf)(4|6|8)|w(4|6|8)a(?:8|16))(?:$|[^a-z0-9])",
    re.I,
)


def page_url(rid, source):
    if not rid:
        return None
    return (
        f"https://huggingface.co/{rid}"
        if source == "hf"
        else f"https://modelscope.cn/models/{rid}"
        if source == "ms"
        else None
    )


def quant_bits(*texts):
    for t in texts:
        for piece in t if isinstance(t, (list, tuple)) else [t]:
            if piece is None:
                continue
            s = str(piece)
            m = _QUANT_RE.search(s)
            if m:
                bits = int(m.group(1))
                if 1 <= bits <= 32:
                    return bits
            m = _GGUF_QUANT_RE.search(s)
            if m:
                return int(m.group(1))
            m = _DTYPE_QUANT_RE.search(s)
            if m:
                return int(m.group(1) or m.group(2))
    return None


def license_from_tags(tags):
    for tag in tags or []:
        if tag is None:
            continue
        raw = str(tag).strip()
        if raw.lower().startswith("license:"):
            val = raw.split(":", 1)[1].strip()
            if val:
                return val
    return None


def engines_for(fmt):
    return ["mlx_lm"] if fmt == "MLX" else ["llama.cpp"] if fmt == "GGUF" else []


def from_cache_row(r, *, human_size, installed, fit_row=None):
    src = r.get("source")
    rid = r.get("repo_id") or r.get("id") or ""
    fit = fit_row
    if fit is None and r.get("fit_label"):
        fit = {
            "label": r["fit_label"],
            "pct": r.get("fit_pct"),
            "basis": r.get("basis") or "size-only",
            "note": None,
            "need_human": None,
            "fit_curve": None,
            "arch": None,
        }
    return {
        "id": rid,
        "author": r.get("author"),
        "name": r.get("name"),
        "downloads": r.get("downloads"),
        "likes": r.get("likes"),
        "last_modified": r.get("last_modified"),
        "format": r.get("format"),
        "quant_bits": r.get("quant_bits"),
        "size_bytes": r.get("size_bytes"),
        "size_human": human_size(r["size_bytes"]) if r.get("size_bytes") else None,
        "size_basis": r.get("size_basis") or "unknown",
        "gated": r.get("gated"),
        "private": r.get("private"),
        "license": r.get("license"),
        "moe": r.get("is_moe") or r.get("moe"),
        "task": r.get("pipeline_tag") or r.get("task"),
        "engines": engines_for(r.get("format")),
        "sources": [src] if src else [],
        "page_url": page_url(rid, src or "hf"),
        "installed": installed(rid),
        "machine_fit": fit,
    }
