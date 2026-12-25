from __future__ import annotations

from ..messages import fields


def tier_rows(total_bytes, fit_tiers, human_size):
    out = []
    for limit, label in fit_tiers:
        if limit is None:
            out.append({"label": label, "max_bytes": None, "max_human": None})
        else:
            mb = int(total_bytes * limit / 100) if total_bytes else None
            out.append(
                {
                    "label": label,
                    "max_bytes": mb,
                    "max_human": human_size(mb) if mb else None,
                }
            )
    return out


def machine_body(
    *,
    platform,
    limit,
    unsupported_note,
    chip,
    mem,
    mem_human,
    machine_key,
    gpu_cores,
    disk_free,
    disk_free_human,
    engines,
    tiers,
    models_dirs,
    downloader,
    is_apple_silicon=None,
    homebrew_prefix=None,
):
    apple = (
        bool(is_apple_silicon)
        if is_apple_silicon is not None
        else limit.get("is_apple_silicon")
    )
    return {
        "platform": platform,
        "is_apple_silicon": apple,
        "homebrew_prefix": homebrew_prefix,
        "memory_kind": limit.get("memory_kind"),
        "available_bytes": limit.get("available_bytes"),
        "available_human": limit.get("available_human"),
        "vram_bytes": limit.get("vram_bytes"),
        "vram_human": limit.get("vram_human"),
        "low_memory": bool(limit.get("low_memory")),
        "fit_supported": bool(limit.get("supported")),
        **fields("fit_unsupported_note", None if limit.get("supported") else unsupported_note),
        "chip": chip,
        "mem_bytes": mem or None,
        "mem_human": mem_human,
        "gpu_limit_bytes": limit["bytes"] or None,
        "gpu_limit_human": limit["human"],
        **fields("gpu_limit_source", limit["source"]),
        "machine_key": machine_key,
        "gpu_cores": gpu_cores,
        "disk_free_bytes": disk_free,
        "disk_free_human": disk_free_human,
        "engines": engines,
        "tiers": tiers,
        "models_dirs": models_dirs,
        "downloader": downloader,
    }
