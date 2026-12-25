from __future__ import annotations

import os
import re
import urllib.request
from urllib.parse import urlencode

from ..adapters.gguf_reader import ARCH_CONFIG_BLOCKS, arch_from_config
from ..adapters.market_http import (
    MARKET_TIMEOUT,
    USER_AGENT,
    hf_base_url,
    http_json,
)
from ..messages import Message
from ..read_models.market_row import (
    engines_for,
    license_from_tags,
    page_url,
    quant_bits,
)

# Bytes per parameter by dtype. Unknown dtypes require quant_bits or return unknown.


DTYPE_BYTES = {
    "F64": 8,
    "I64": 8,
    "U64": 8,
    "F32": 4,
    "U32": 4,
    "I32": 4,
    "F16": 2,
    "BF16": 2,
    "U16": 2,
    "I16": 2,
    "U8": 1,
    "I8": 1,
    "INT8": 1,
    "UINT8": 1,
    "FP8": 1,
    "F8_E4M3": 1,
    "F8_E5M2": 1,
    "BOOL": 1,
    "F6": 0.75,
    "I6": 0.75,
    "U6": 0.75,
    "F4": 0.5,
    "FP4": 0.5,
    "NF4": 0.5,
    "I4": 0.5,
    "U4": 0.5,
    "INT4": 0.5,
    "UINT4": 0.5,
    "Q4": 0.5,
    "I2": 0.25,
    "U2": 0.25,
    "INT2": 0.25,
    "UINT2": 0.25,
}
_PACKED_OR_QUANT_DTYPES = frozenset(
    {
        "U32",
        "I32",
        "U16",
        "I16",
        "U8",
        "I8",
        "INT8",
        "UINT8",
        "FP8",
        "F8_E4M3",
        "F8_E5M2",
        "F6",
        "I6",
        "U6",
        "F4",
        "FP4",
        "NF4",
        "I4",
        "U4",
        "INT4",
        "UINT4",
        "Q4",
        "I2",
        "U2",
        "INT2",
        "UINT2",
    }
)
_FLOAT_DTYPES = frozenset({"F64", "F32", "F16", "BF16"})

HF_SORT = {
    "downloads": "downloads",
    "likes": "likes",
    "modified": "lastModified",
    "trending": "trendingScore",
}


_WEIGHT_EXTS = (".safetensors", ".gguf", ".bin", ".pt", ".pth", ".sft", ".ckpt")


def _siblings_weight_bytes(siblings):
    """Sum exact byte sizes of weight files when siblings includes file sizes."""
    if not isinstance(siblings, list):
        return None
    total = 0
    found = False
    for s in siblings:
        if not isinstance(s, dict):
            continue
        name = s.get("rfilename") or s.get("name") or ""
        size = s.get("size")
        if (
            isinstance(size, int)
            and size >= 0
            and os.path.splitext(name)[1].lower() in _WEIGHT_EXTS
        ):
            total += size
            found = True
    return total if found and total > 0 else None


def _config_quant_bits(cfg):
    """Extract quantization bit-width from model config quantization fields."""
    if not isinstance(cfg, dict):
        return None
    blocks = [cfg] + [
        cfg[k] for k in ARCH_CONFIG_BLOCKS if isinstance(cfg.get(k), dict)
    ]
    for block in blocks:
        for key in ("quantization", "quantization_config"):
            q = block.get(key)
            if not isinstance(q, dict):
                continue
            bits = q.get("bits")
            if isinstance(bits, int) and not isinstance(bits, bool) and 1 <= bits <= 32:
                return bits
            if q.get("load_in_4bit") is True:
                return 4
            if q.get("load_in_8bit") is True:
                return 8
            method_bits = quant_bits(q.get("quant_method"))
            if method_bits is not None:
                return method_bits
    return None


def params_bytes(sf, *, quant_bits=None):
    """Estimate model byte size from safetensors.parameters and optional quant_bits."""
    dist = sf.get("parameters") if isinstance(sf, dict) else None
    if not isinstance(dist, dict) or not dist:
        return None, "unknown"
    parsed = {}
    try:
        for d, c in dist.items():
            val = int(c)
            if val < 0:
                return None, "unknown"
            parsed[str(d).upper()] = val
    except (TypeError, ValueError):
        return None, "unknown"

    unknown = [d for d in parsed if d not in DTYPE_BYTES]
    qbits = (
        quant_bits
        if isinstance(quant_bits, int)
        and not isinstance(quant_bits, bool)
        and 1 <= quant_bits <= 32
        else None
    )
    if unknown and qbits is None:
        return None, "unknown"

    has_packed = any(d in _PACKED_OR_QUANT_DTYPES and c > 0 for d, c in parsed.items())
    if has_packed:
        n = round(
            sum(
                c * (DTYPE_BYTES[d] if d in DTYPE_BYTES else qbits / 8)
                for d, c in parsed.items()
            )
        )
        return n, ("estimated" if unknown else "safetensors")

    if qbits is not None and qbits < 16:
        # Unpacked float counts on a quantized repo represent logical parameters.
        n = round(
            sum(
                c
                * (
                    qbits / 8
                    if (d in _FLOAT_DTYPES or d not in DTYPE_BYTES)
                    else DTYPE_BYTES[d]
                )
                for d, c in parsed.items()
            )
        )
        return n, "estimated"

    n = round(sum(c * DTYPE_BYTES[d] for d, c in parsed.items()))
    return n, "safetensors"


MAX_README_BYTES = 1 << 20


class HuggingFaceClientAdapter:
    def __init__(self, *, human_size, machine_fit, installed):
        self._human_size = human_size
        self._machine_fit = machine_fit
        self._installed = installed

    def search_rows(self, q, fmt, sort, limit, task="", page=1):
        params = [
            ("sort", HF_SORT[sort]),
            ("limit", str(limit)),
            ("expand[]", "safetensors"),
            ("expand[]", "downloads"),
            ("expand[]", "tags"),
            ("expand[]", "gated"),
            ("expand[]", "private"),
            ("expand[]", "config"),
            ("expand[]", "likes"),
            ("expand[]", "lastModified"),
            ("expand[]", "pipeline_tag"),
        ]
        if q:
            params.append(("search", q))
        if task:
            params.append(("pipeline_tag", task))
        skip = max(0, (page - 1) * limit)
        if skip:
            params.append(("skip", str(skip)))
        if fmt == "mlx":
            params.append(("filter", "mlx"))
        elif fmt == "gguf":
            params.append(("filter", "gguf"))
        rows = http_json(f"{hf_base_url()}/api/models?" + urlencode(params))
        out = []
        for m in rows if isinstance(rows, list) else []:
            rid = (m.get("id") or "").strip()
            if not rid or "/" not in rid:
                continue
            author, _, name = rid.partition("/")
            raw_tags = [str(t) for t in (m.get("tags") or [])]
            tags = [t.lower() for t in raw_tags]
            fmt_hit = (
                ("GGUF" if "gguf" in tags else "MLX")
                if ("mlx" in tags or "gguf" in tags)
                else ("MLX" if fmt == "mlx" else "GGUF" if fmt == "gguf" else None)
            )
            qbits = _config_quant_bits(m.get("config")) or quant_bits(tags, rid)
            weight_bytes = _siblings_weight_bytes(m.get("siblings"))
            if weight_bytes is not None:
                size_bytes, basis = weight_bytes, "blobs"
            else:
                size_bytes, basis = params_bytes(m.get("safetensors"), quant_bits=qbits)
            lm = m.get("lastModified") or ""
            arch = arch_from_config(m.get("config"))
            row = {
                "id": rid,
                "author": author,
                "name": name,
                "downloads": m.get("downloads"),
                "likes": m.get("likes"),
                "last_modified": lm[:10] if lm else None,
                "format": fmt_hit,
                "quant_bits": qbits,
                "size_bytes": size_bytes,
                "size_basis": basis,
                "gated": bool(m.get("gated")),
                "private": m["private"] if isinstance(m.get("private"), bool) else None,
                "license": license_from_tags(raw_tags),
                "moe": bool(set(tags) & {"moe", "mixture-of-experts"}),
                "task": m.get("pipeline_tag") or None,
                "page_url": page_url(rid, "hf"),
                "engines": engines_for(fmt_hit),
            }
            if arch:
                row["_arch"] = arch
                row["_arch_basis"] = "mlx-config"
            out.append(row)
        return {
            "rows": out,
            "total": None,
            "note": Message("hf_no_total"),
            "raw": len(rows) if isinstance(rows, list) else 0,
        }

    def readme(self, rid):
        req = urllib.request.Request(
            f"{hf_base_url()}/{rid}/raw/main/README.md",
            headers={"User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(req, timeout=MARKET_TIMEOUT) as resp:
                text = resp.read(MAX_README_BYTES).decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return None
        if re.match(r"^---\r?\n\S+:", text):
            text = re.sub(r"^---\r?\n.*?\r?\n---\r?\n?", "", text, count=1, flags=re.S)
        text = re.sub(r"<[^>]+>", " ", text)
        text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
        text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
        lines, out = text.split("\n"), []
        for raw in lines:
            line = re.sub(r"[ \t]+", " ", raw).rstrip()
            if not line and out and not out[-1]:
                continue
            out.append(line)
        return "\n".join(out).strip()[:6000]

    def quantized(self, rid, limit=60):
        try:
            rows = http_json(
                f"{hf_base_url()}/api/models?"
                + urlencode(
                    {
                        "filter": f"base_model:quantized:{rid}",
                        "sort": "downloads",
                        "limit": max(1, min(int(limit), 100)),
                    }
                )
                + "&expand%5B%5D=downloads&expand%5B%5D=tags&expand%5B%5D=safetensors"
            )
        except Exception:  # noqa: BLE001
            return None
        out = []
        for m in rows if isinstance(rows, list) else []:
            tags = [str(t).lower() for t in (m.get("tags") or [])]
            fmt = "GGUF" if "gguf" in tags else "MLX" if "mlx" in tags else None
            if not fmt:
                continue
            rid2 = m.get("id") or ""
            qbits2 = _config_quant_bits(m.get("config")) or quant_bits(tags, rid2)
            q_size = _siblings_weight_bytes(m.get("siblings"))
            if q_size is None:
                q_size = params_bytes(m.get("safetensors"), quant_bits=qbits2)[0]
            out.append(
                {
                    "id": rid2,
                    "format": fmt,
                    "quant_bits": qbits2,
                    "downloads": m.get("downloads"),
                    "size_bytes": q_size,
                    "installed": self._installed(rid2),
                }
            )
        for r in out:
            r["size_human"] = (
                self._human_size(r["size_bytes"]) if r["size_bytes"] else None
            )
            r["machine_fit"] = self._machine_fit(r["size_bytes"])
        return out or None

    def detail(self, rid, *, local_info):
        d = http_json(
            f"{hf_base_url()}/api/models/"
            + rid
            + "?blobs=true&expand[]=usedStorage&expand[]=gated&expand[]=private"
            "&expand[]=tags&expand[]=downloads&expand[]=likes&expand[]=lastModified"
        )
        files = []
        for s in d.get("siblings") or []:
            name = s.get("rfilename") or ""
            size = s.get("size")
            if isinstance(size, int) and size >= 0:
                files.append(
                    {"name": name, "size": size, "human": self._human_size(size)}
                )
        total = d.get("usedStorage")
        if not isinstance(total, int) or total < 0:
            total = sum(f["size"] for f in files) or None
        weight = (
            sum(
                f["size"]
                for f in files
                if os.path.splitext(f["name"])[1].lower() in _WEIGHT_EXTS
            )
            or None
        )
        tags = [str(t) for t in (d.get("tags") or [])]
        license_hit = license_from_tags(tags)
        lm = d.get("lastModified") or ""
        return {
            "id": rid,
            "source": "hf",
            "gated": bool(d.get("gated")),
            "private": d["private"] if isinstance(d.get("private"), bool) else None,
            "license": license_hit,
            "tags": tags,
            "files": files,
            "weight_bytes": weight,
            "total_bytes": total,
            "size_basis": "blobs",
            "machine_fit": self._machine_fit(weight if weight is not None else total),
            "local": local_info(rid),
            "quantized": self.quantized(rid),
            "readme": self.readme(rid),
            "last_modified": lm[:10] if lm else None,
            "downloads": d.get("downloads"),
            "likes": d.get("likes"),
        }
