"""Shared local architecture extraction and fit-curve projection helpers."""

from __future__ import annotations

import os
import threading

GGUF_HEAD_BYTES = 1 << 20


class LocalArchCache:
    """Thread-safe bounded cache for per-(path, mtime, format) local arch lookups."""

    def __init__(self, max_entries: int = 200) -> None:
        self._max = max_entries
        self._lock = threading.Lock()
        self._entries: dict[
            tuple[str, int | None, str], tuple[dict | None, str, str | None, int | None]
        ] = {}

    def resolve(
        self,
        fs,
        gguf,
        asset: dict,
        *,
        refresh: bool = False,
        cfg: dict | None = None,
        log=None,
    ):
        key = (
            asset.get("path") or "",
            asset.get("dir_mtime"),
            asset.get("format") or "",
        )
        if not refresh:
            with self._lock:
                cached = self._entries.get(key)
            if cached is not None:
                return cached
        info = extract_local_arch(fs, gguf, asset.get("path") or "", cfg=cfg, log=log)
        with self._lock:
            if len(self._entries) >= self._max:
                self._entries.pop(next(iter(self._entries)))
            self._entries[key] = info
        return info


def detail_fit_fields(
    fs,
    gguf,
    fit,
    hw,
    arch_cache: LocalArchCache,
    asset: dict,
    *,
    refresh=False,
    log=None,
):
    """Compute (layers, kv_heads, ctx_max, fit_projection) for ModelDetail."""
    arch, basis, note, weight_override = arch_cache.resolve(
        fs, gguf, asset, refresh=refresh, log=log
    )
    weight = weight_override or asset.get("size_bytes")
    fit_projection = build_fit_projection(
        fit=fit,
        hw=hw,
        weight=weight,
        arch=arch,
        basis=basis,
        note=note,
        keep_arch_without_curve=True,
    )
    layers = (
        arch["layers"]
        if arch and arch.get("layers") is not None
        else asset.get("layers")
    )
    kv_heads = arch.get("kv_heads") if arch else None
    ctx_max = (
        arch["ctx_max"]
        if arch and arch.get("ctx_max") is not None
        else (asset.get("config_summary") or {}).get("context_length")
    )
    return layers, kv_heads, ctx_max, fit_projection


def config_summary_from_cfg(cfg):
    """Extract concise config.json summary fields when present."""
    if not isinstance(cfg, dict):
        return {}
    out = {}
    text = cfg.get("text_config") or {}
    if cfg.get("model_type"):
        out["model_type"] = cfg["model_type"]
    arch = cfg.get("architectures")
    if isinstance(arch, list) and arch:
        out["architecture"] = arch[0]
    q = cfg.get("quantization") or cfg.get("quantization_config")
    if isinstance(q, dict) and q.get("bits"):
        out["quantization"] = (
            f"{q['bits']}-bit (group {q.get('group_size', '?')}, {q.get('mode', '?')})"
        )
    for key in ("max_position_embeddings", "max_context", "context_length"):
        v = cfg.get(key) or text.get(key)
        if v:
            out["context_length"] = v
            break
    if text.get("dtype"):
        out["dtype"] = text["dtype"]
    return out


def extract_asset_arch_facts(
    *,
    fs,
    gguf,
    arch_cache: LocalArchCache,
    name: str,
    path: str,
    fmt: str,
    mtime,
    cfg: dict | None,
    shards: int,
    summary: dict,
    log=None,
):
    """Extract (bits, layers, quant_label, model_type) across directory and GGUF models."""
    bits, layers, quant_label = None, None, None
    if isinstance(cfg, dict):
        q = cfg.get("quantization") or cfg.get("quantization_config")
        bits = q.get("bits") if isinstance(q, dict) else None
        text_cfg = (
            cfg.get("text_config") if isinstance(cfg.get("text_config"), dict) else {}
        )
        layers = (
            cfg.get("num_hidden_layers")
            or cfg.get("n_layers")
            or text_cfg.get("num_hidden_layers")
            or text_cfg.get("n_layers")
            or None
        )
        quant_label = f"{bits}bit" if bits else None
    arch, _basis, _note, _weight_override = arch_cache.resolve(
        fs,
        gguf,
        {"path": path, "dir_mtime": mtime, "format": fmt},
        refresh=True,
        cfg=cfg,
        log=log,
    )
    if layers is None and arch and arch.get("layers") is not None:
        layers = arch["layers"]
    if not summary.get("model_type") and arch and arch.get("name"):
        summary["model_type"] = arch["name"]
    return bits, layers, quant_label


def _extract_gguf_head_arch(fs, gguf, head_path: str, log=None):
    """Parse GGUF header metadata from prefix bytes via AssetFilesystemPort."""
    read_head = getattr(fs, "read_head", None)
    if not callable(read_head) or gguf is None:
        return None, None
    buf = read_head(head_path, GGUF_HEAD_BYTES)
    if not buf:
        return None, "GGUF 文件头不可读，按体积粗判"
    try:
        kv, used = gguf.gguf_kv(buf)
        arch = gguf.arch_from_gguf_kv(kv)
    except Exception as exc:  # noqa: BLE001 - corrupt or truncated GGUF falls back cleanly
        if log is not None:
            log.debug(
                "local_gguf_header_parse_failed file=%s error=%s",
                os.path.basename(head_path),
                type(exc).__name__,
            )
        return None, "GGUF 文件头解析失败，按体积粗判"
    if not arch:
        return None, f"GGUF 文件头缺少完整架构字段（解析 {used} 字节），按体积粗判"
    return (
        arch,
        f"架构参数读自 {os.path.basename(head_path)} 的 GGUF 文件头（{used} 字节）",
    )


def extract_local_arch(fs, gguf, path: str, cfg: dict | None = None, log=None):
    """Extract normalized model arch -> (arch, basis, note, weight_bytes_override)."""
    if gguf is None or not path:
        return None, "size-only", None, None
    if not fs.is_dir(path):
        if path.lower().endswith(".gguf"):
            arch, note = _extract_gguf_head_arch(fs, gguf, path, log=log)
            return (arch, "gguf-header" if arch else "size-only", note, None)
        return None, "size-only", None, None
    config_obj = (
        cfg if cfg is not None else fs.read_json(os.path.join(path, "config.json"))
    )
    arch = gguf.arch_from_config(config_obj)
    if arch:
        return arch, "mlx-config", "架构参数读自本地 config.json", None
    list_gguf = getattr(fs, "list_gguf_files", None)
    if callable(list_gguf):
        files = list_gguf(path) or []
        variants = gguf.gguf_variants(files)
        if variants:
            small = min(variants, key=lambda k: variants[k]["bytes"])
            head_name = variants[small]["head"]
            head_item = next((f for f in files if f.get("name") == head_name), None)
            head_path = (
                head_item.get("path") if head_item else os.path.join(path, head_name)
            )
            arch, note = _extract_gguf_head_arch(fs, gguf, head_path, log=log)
            weight_override = (
                variants[small]["bytes"]
                if len(variants) == 1 and variants[small].get("bytes")
                else None
            )
            return (
                arch,
                "gguf-header" if arch else "size-only",
                note,
                weight_override,
            )
    note = (
        "本地 config.json 缺少完整架构字段，按体积粗判"
        if config_obj
        else "未找到可用的 config.json 或 GGUF 文件，按体积粗判"
    )
    return None, "size-only", note, None


def build_fit_projection(
    *,
    fit,
    hw,
    weight,
    arch,
    basis: str,
    note: str | None,
    keep_arch_without_curve: bool = False,
) -> dict:
    """Compute fit_curve, max_ctx fields, and default-tier aligned machine_fit."""
    curve, max_ctx, ctx_cap = (
        fit.curve(weight, arch) if (arch and weight) else (None, None, None)
    )
    limit = hw.gpu_limit()
    limit_bytes = limit.get("bytes") if isinstance(limit, dict) else None
    limit_human = limit.get("human") if isinstance(limit, dict) else None
    out: dict = {
        "basis": basis if curve else "size-only",
        "arch": arch if (curve or keep_arch_without_curve) else None,
        "fit_curve": curve,
        "max_ctx": max_ctx,
        "max_ctx_human": fit.max_ctx_human(max_ctx) if curve else None,
        "max_ctx_limit": ctx_cap,
        "fit_basis_note": note,
        "gpu_limit_bytes": limit_bytes,
        "gpu_limit_human": limit_human,
        "machine_key": hw.machine_key(),
    }
    if curve:
        out["max_ctx_note"] = (
            "把可用上限用满（100%）时的天花板；档位表里 ≥75% 已算超限，"
            "所以能舒服跑的比这个数小"
        )
        row = next((r for r in curve if r.get("default")), curve[0])
        is_unified = (
            limit.get("memory_kind") == "unified" if isinstance(limit, dict) else True
        )
        cap_label = "GPU 可用上限" if is_unified else "可用内存/显存估算上限"
        cap_short = "可用" if is_unified else "估算上限"
        out["machine_fit"] = {
            "label": row["fit"],
            "pct": row["pct"],
            "basis": out["basis"],
            "ctx": row["ctx"],
            "need_bytes": row.get("need_bytes"),
            "need_human": row.get("need_human"),
            "note": (
                f"{row['label']} 上下文下约需 {row['need_human']}，占{cap_label}"
                f" {row['pct']}%（{cap_short} {limit_human}；权重+KV cache+激活+800M 框架开销）"
            ),
        }
    elif weight:
        rough = fit.machine_fit(weight)
        if rough:
            out["machine_fit"] = dict(
                rough,
                need_human=None,
                note=f"{rough['note']}。{note}" if note else rough["note"],
            )
    return out
