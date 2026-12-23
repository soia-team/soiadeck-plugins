from __future__ import annotations

import re
import urllib.request
from urllib.parse import quote

from ..adapters.market_http import (
    MARKET_TIMEOUT,
    USER_AGENT,
    hf_base_url,
    modelscope_base_url,
)

GGUF_HEAD_BYTES = 1 << 20
GGUF_HEAD_CHUNK = 1 << 16
GGUF_SHARD_RE = re.compile(r"-(\d{5})-of-(\d{5})\.gguf$", re.I)
GGUF_SCALAR = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}
GGUF_SIGNED = {1, 3, 5, 11}  # I8/I16/I32/I64
GGUF_FLOAT = {6, 12}
GGUF_STRING, GGUF_ARRAY = 8, 9
GGUF_ARRAY_MAX = 4096
ARCH_CONFIG_BLOCKS = ("text_config", "llm_config", "language_config")


class GGUFShortError(Exception):
    pass


def gg_uint(buf, off, n):
    if off + n > len(buf):
        raise GGUFShortError
    return int.from_bytes(buf[off : off + n], "little"), off + n


def gg_str(buf, off):
    ln, off = gg_uint(buf, off, 8)
    if ln > len(buf) or off + ln > len(buf):
        raise GGUFShortError
    return buf[off : off + ln].decode("utf-8", "replace"), off + ln


def gg_value(buf, off, vtype):
    if vtype == GGUF_STRING:
        return gg_str(buf, off)
    if vtype == GGUF_ARRAY:
        etype, off = gg_uint(buf, off, 4)
        count, off = gg_uint(buf, off, 8)
        if count > GGUF_ARRAY_MAX:
            raise GGUFShortError
        if etype == GGUF_STRING:
            vals = []
            for _ in range(count):
                s, off = gg_str(buf, off)
                vals.append(s)
            return vals, off
        size = GGUF_SCALAR.get(etype)
        if size is None:
            raise GGUFShortError
        if off + size * count > len(buf):
            raise GGUFShortError
        if etype in GGUF_FLOAT:
            return None, off + size * count
        vals = [
            int.from_bytes(
                buf[off + i * size : off + (i + 1) * size],
                "little",
                signed=etype in GGUF_SIGNED,
            )
            for i in range(count)
        ]
        return vals, off + size * count
    size = GGUF_SCALAR.get(vtype)
    if size is None or off + size > len(buf):
        raise GGUFShortError
    if vtype in GGUF_FLOAT:
        return None, off + size
    val = int.from_bytes(buf[off : off + size], "little", signed=vtype in GGUF_SIGNED)
    return (bool(val) if vtype == 7 else val), off + size


def gguf_kv(buf):
    if buf[:4] != b"GGUF":
        return {}, 0
    off = 4
    ver, off = gg_uint(buf, off, 4)
    if ver not in (2, 3):
        return {}, off
    _tensors, off = gg_uint(buf, off, 8)
    kv_count, off = gg_uint(buf, off, 8)
    kv, need = {}, ()
    for _ in range(kv_count):
        try:
            key, off = gg_str(buf, off)
            vtype, off = gg_uint(buf, off, 4)
            if need and key.startswith("tokenizer.") and all(k in kv for k in need):
                break
            val, off = gg_value(buf, off, vtype)
        except GGUFShortError:
            break
        kv[key] = val
        if key == "general.architecture" and isinstance(val, str):
            need = (
                f"{val}.block_count",
                f"{val}.attention.head_count_kv",
                f"{val}.embedding_length",
                f"{val}.context_length",
            )
        if (
            need
            and all(k in kv for k in need)
            and f"{kv.get('general.architecture')}.attention.value_length" in kv
        ):
            break
    return kv, off


def arch_from_gguf_kv(kv):
    a = kv.get("general.architecture")
    if not isinstance(a, str) or not a:
        return None

    def num(key):
        v = kv.get(key)
        if isinstance(v, list):
            v = max([x for x in v if isinstance(x, int)] or [0])
        return v if isinstance(v, int) and v > 0 else None

    layers, kv_heads = num(f"{a}.block_count"), num(f"{a}.attention.head_count_kv")
    hidden, heads = num(f"{a}.embedding_length"), num(f"{a}.attention.head_count")
    head_dim = hidden // heads if hidden and heads else None
    klen = num(f"{a}.attention.key_length") or head_dim
    vlen = num(f"{a}.attention.value_length") or klen
    if not (layers and kv_heads and hidden and klen and vlen):
        return None
    return {
        "name": a,
        "layers": layers,
        "kv_heads": kv_heads,
        "heads": heads,
        "k_len": klen,
        "v_len": vlen,
        "hidden": hidden,
        "ctx_max": num(f"{a}.context_length"),
    }


def arch_from_config(cfg):
    if not isinstance(cfg, dict):
        return None
    blocks = [cfg] + [
        cfg[k] for k in ARCH_CONFIG_BLOCKS if isinstance(cfg.get(k), dict)
    ]
    block = next(
        (b for b in blocks if isinstance(b.get("num_hidden_layers"), int)), None
    )
    if block is None:
        return None

    def num(key):
        v = block.get(key)
        if not isinstance(v, int):
            v = cfg.get(key)
        return v if isinstance(v, int) and v > 0 else None

    layers, hidden = num("num_hidden_layers"), num("hidden_size")
    heads = num("num_attention_heads")
    kv_heads = num("num_key_value_heads") or heads
    head_dim = num("head_dim") or (hidden // heads if hidden and heads else None)
    if not (layers and hidden and kv_heads and head_dim):
        return None
    return {
        "name": (block.get("model_type") or cfg.get("model_type") or None),
        "layers": layers,
        "kv_heads": kv_heads,
        "heads": heads,
        "k_len": head_dim,
        "v_len": head_dim,
        "hidden": hidden,
        "ctx_max": num("max_position_embeddings"),
    }


def gguf_variants(files):
    out = {}
    for f in files:
        name = f.get("name") or ""
        low = name.lower()
        if not low.endswith(".gguf") or "imatrix" in low or "mmproj" in low:
            continue
        m = GGUF_SHARD_RE.search(name)
        key = name[: m.start()] if m else name[:-5]
        v = out.setdefault(key, {"bytes": 0, "head": None, "parts": 0})
        v["bytes"] += f.get("size") or 0
        v["parts"] += 1
        if not m or m.group(1) == "00001":
            v["head"] = name
    return {k: v for k, v in out.items() if v["head"]}


def gguf_head_fetch(url):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Range": f"bytes=0-{GGUF_HEAD_BYTES - 1}"},
    )
    buf = b""
    with urllib.request.urlopen(req, timeout=MARKET_TIMEOUT) as resp:
        while len(buf) < GGUF_HEAD_BYTES:
            chunk = resp.read(min(GGUF_HEAD_CHUNK, GGUF_HEAD_BYTES - len(buf)))
            if not chunk:
                break
            buf += chunk
            if arch_from_gguf_kv(gguf_kv(buf)[0]):
                break
    return buf, len(buf)


def config_json_url(rid, source):
    if source == "ms":
        return f"{modelscope_base_url()}/models/{rid}/resolve/master/config.json"
    return f"{hf_base_url()}/{rid}/raw/main/config.json"


def file_url(rid, source, name):
    q = quote(name)
    if source == "ms":
        return f"{modelscope_base_url()}/models/{rid}/resolve/master/{q}"
    return f"{hf_base_url()}/{rid}/resolve/main/{q}"


class GgufReaderAdapter:
    def arch_from_config(self, cfg):
        return arch_from_config(cfg)

    def arch_from_gguf_kv(self, kv):
        return arch_from_gguf_kv(kv)

    def config_json_url(self, rid, source):
        return config_json_url(rid, source)

    def file_url(self, rid, source, name):
        return file_url(rid, source, name)

    def gguf_head_fetch(self, url):
        return gguf_head_fetch(url)

    def gguf_kv(self, buf):
        return gguf_kv(buf)

    def gguf_variants(self, files):
        return gguf_variants(files)
