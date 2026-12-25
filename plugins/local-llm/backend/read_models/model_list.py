from __future__ import annotations

import os

from ..domain.model_compatibility import assess_compatibility
from ..messages import say
from ..runtime_context import current, expand_user


def _norm_path(path):
    return os.path.normpath(expand_user(path)) if path else None


def active_downloads_by_path(download_tasks):
    if download_tasks is None:
        return {}
    try:
        raw = download_tasks()
    except Exception:  # noqa: BLE001
        return {}
    if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[1], dict):
        tasks = raw[1].get("tasks") or []
    elif isinstance(raw, dict):
        tasks = raw.get("tasks") or []
    else:
        tasks = raw or []
    out: dict[str, dict] = {}
    for task in tasks:
        if not isinstance(task, dict) or task.get("state") not in (
            "downloading",
            "verifying",
        ):
            continue
        target = task.get("target")
        if not isinstance(target, str) or not target:
            continue
        progress = {
            "task_id": task.get("task_id"),
            "state": task.get("state"),
            "bytes_done": task.get("bytes_done"),
            "bytes_total": task.get("bytes_total"),
            "files_done": task.get("files_done"),
            "files_total": task.get("files_total"),
            "speed_bps": task.get("speed_bps"),
            "eta_seconds": task.get("eta_seconds"),
        }
        out[_norm_path(target)] = progress
        try:
            out[os.path.realpath(target)] = progress
        except OSError:
            pass
    return out


def download_progress_for(path, active_downloads):
    if not path or not active_downloads:
        return None
    hit = active_downloads.get(_norm_path(path))
    if hit is not None:
        return hit
    try:
        return active_downloads.get(os.path.realpath(path))
    except OSError:
        return None


def _build_runtime_block(rt, running):
    if not running:
        return None, None
    rss_bytes = (
        round(float(rt["rss_mb"]) * 1024 * 1024)
        if rt.get("rss_mb") is not None
        else None
    )
    runtime = {
        "pid": rt["pid"],
        "engine": rt.get("engine"),
        "port": rt.get("port"),
        "role": rt.get("role"),
        "cpu_percent": None if rt.get("cpu_pct") is None else f"{rt['cpu_pct']:.1f}",
        "rss": None if rt.get("rss_mb") is None else f"{rt['rss_mb'] / 1024:.1f} GB",
        "rss_mb": rt.get("rss_mb"),
        "rss_bytes": rss_bytes,
        "cpu_pct": rt.get("cpu_pct"),
        "updated_at": rt.get("updated_at"),
    }
    return runtime, rss_bytes


def compose_model_row(
    asset,
    rt,
    now,
    *,
    info,
    expected_engine,
    machine_fit,
    runtime_generation,
    home,
    download_progress=None,
    last_test=None,
    trust_remote_code=False,
    trust_remote_code_supported=False,
    trust_remote_code_unsupported_reason=None,
    layers=None,
    kv_heads=None,
    ctx_max=None,
    fit_projection=None,
):
    rt = rt or {}
    running = None
    if rt.get("pid") is not None:
        running = {
            "pid": rt["pid"],
            "engine": rt.get("engine"),
            "port": rt.get("port"),
            "role": rt.get("role"),
            "listening": rt.get("listening"),
        }
    runtime, rss_bytes = _build_runtime_block(rt, running)
    traits = asset["format"] + (
        f" · {asset['quant_label']}" if asset.get("quant_label") else ""
    )
    updated = rt.get("updated_at")
    downloading = bool(rt.get("downloading")) or bool(download_progress)
    raw_state = rt.get("state") or "unknown"
    state = "downloading" if (downloading and not running) else raw_state
    summary = asset.get("config_summary") or {}
    architectures = summary.get("architectures")
    if not isinstance(architectures, list) and summary.get("architecture"):
        architectures = [summary["architecture"]]
    compat = assess_compatibility(
        model_type=asset.get("model_type"),
        engine=running["engine"] if running and running.get("engine") else expected_engine,
        architectures=architectures,
        custom_code_detected=bool(summary.get("custom_code_detected")),
        mlx_venv=current().mlx_venv,
    )
    effective_fit = (
        fit_projection["machine_fit"]
        if isinstance(fit_projection, dict) and fit_projection.get("machine_fit")
        else machine_fit
    )
    row = {
        "name": asset["name"],
        "path": asset["path"],
        "path_display": "~" + asset["path"][len(home) :]
        if home and asset["path"].startswith(home)
        else asset["path"],
        "state": state,
        "size": asset.get("size_human") or "?",
        "size_bytes": asset.get("size_bytes"),
        "files": asset.get("files"),
        "resident_bytes": rss_bytes,
        "last_test": last_test,
        "download_progress": download_progress,
        "format": asset["format"],
        "format_traits": traits,
        "engine": running["engine"]
        if running and running.get("engine")
        else expected_engine,
        "engine_expected": running is None,
        "engine_current": running.get("engine") if running else None,
        "engines_supported": asset.get("engines_supported") or [expected_engine],
        "machine_fit": effective_fit,
        **say("accel", f"accel.{asset.get('accel') or 'none'}"),
        "usage": asset.get("usage_note"),
        "config": asset.get("config"),
        "runtime_generation": runtime_generation,
        "config_registered": info.get("config"),
        "port": asset.get("port"),
        "recommended": bool(info.get("recommended")),
        "downloading": downloading,
        "running": running,
        "runtime": runtime,
        "asset_role": asset.get("role"),
        "quant_bits": asset.get("quant_bits"),
        "model_type": asset.get("model_type"),
        "layers": layers if layers is not None else asset.get("layers"),
        "shards": asset.get("shards"),
        "supports_thinking": bool(asset.get("supports_thinking")),
        "runnable": bool(compat["runnable"]),
        "unsupported_reason": compat["unsupported_reason"],
        "unsupported_reason_code": compat["unsupported_reason_code"],
        "unsupported_reason_args": compat["unsupported_reason_args"],
        "suggested_engines": compat["suggested_engines"],
        "custom_code_detected": bool(summary.get("custom_code_detected")),
        "trust_remote_code": bool(trust_remote_code_supported and trust_remote_code),
        "trust_remote_code_supported": bool(trust_remote_code_supported),
        "trust_remote_code_unsupported_reason": trust_remote_code_unsupported_reason,
        "state_updated_at": updated,
        "state_age_seconds": None if updated is None else max(0, round(now - updated)),
        "assets_scanned_at": asset.get("scanned_at"),
    }
    if isinstance(fit_projection, dict):
        row["kv_heads"] = kv_heads
        row["ctx_max"] = ctx_max
        row["arch"] = fit_projection.get("arch")
        row["basis"] = fit_projection.get("basis")
        row["fit_basis_note"] = fit_projection.get("fit_basis_note")
        row["fit_basis_note_code"] = fit_projection.get("fit_basis_note_code")
        row["fit_basis_note_args"] = fit_projection.get("fit_basis_note_args")
        row["fit_curve"] = fit_projection.get("fit_curve")
        row["max_ctx"] = fit_projection.get("max_ctx")
        row["max_ctx_human"] = fit_projection.get("max_ctx_human")
        row["max_ctx_note"] = fit_projection.get("max_ctx_note")
        row["max_ctx_note_code"] = fit_projection.get("max_ctx_note_code")
        row["max_ctx_note_args"] = fit_projection.get("max_ctx_note_args")
        row["max_ctx_limit"] = fit_projection.get("max_ctx_limit")
        row["gpu_limit_bytes"] = fit_projection.get("gpu_limit_bytes")
        row["gpu_limit_human"] = fit_projection.get("gpu_limit_human")
    return row
