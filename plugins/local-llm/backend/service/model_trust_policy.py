"""Single-model trust_remote_code policy evaluation, probe, and target resolution."""

from __future__ import annotations

import os

from ..domain.trust_remote_code import (
    TrustRemoteCodeRollbackError,
    digests_match,
    evaluate_trust_remote_code_support,
    is_valid_single_model_name,
)
from ..ports.model_code_digest import (
    ModelCodeDigestError,
    ModelCodeDigestPort,
)
from ..runtime_context import expand_user


def has_custom_code(fs, path: str, cfg: object) -> bool:
    """Read-only probe for custom-code markers without enabling execution."""
    if isinstance(cfg, dict) and cfg.get("model_file") is not None:
        return True
    if (
        isinstance(cfg, dict)
        and isinstance(cfg.get("auto_map"), dict)
        and cfg["auto_map"]
    ):
        return True
    try:
        entries = fs.list_dir(path)
    except OSError:
        return False
    return any(not item.startswith(".") and item.endswith(".py") for item in entries)


def trust_remote_code_state(
    asset: dict,
    *,
    specs: dict,
    trusted_map: dict,
    expected: str,
    code_digest: ModelCodeDigestPort | None = None,
) -> tuple[bool, bool, str | None]:
    """Return (enabled, supported, unsupported_reason) for one scanned model asset."""
    cfg = asset.get("config")
    spec = specs.get(cfg) if cfg else None
    has_draft = bool(spec.get("draft")) if isinstance(spec, dict) else False
    supported, unsupported_reason = evaluate_trust_remote_code_support(
        engine=expected,
        asset_role=asset.get("role"),
        has_draft=has_draft,
        config=cfg,
    )
    raw_path = str(asset["path"]) if asset.get("path") else ""
    canonical = os.path.realpath(expand_user(raw_path)) if raw_path else ""
    entry = trusted_map.get(canonical) if isinstance(trusted_map, dict) else None
    if not (supported and isinstance(entry, dict) and entry.get("enabled") is True):
        return False, supported, unsupported_reason
    if code_digest is None or not raw_path:
        return False, supported, unsupported_reason
    try:
        live_digest = code_digest.compute(raw_path)
    except (ModelCodeDigestError, OSError):
        return False, supported, unsupported_reason
    enabled = digests_match(entry.get("code_digest"), live_digest)
    return enabled, supported, unsupported_reason


def build_target(
    name: str,
    *,
    assets: dict,
    specs: dict,
    trusted_map: dict,
    expected_engine_fn,
    code_digest: ModelCodeDigestPort | None = None,
) -> dict | None:
    """Resolve one scanned model asset and its single-process trust_remote_code eligibility."""
    if not is_valid_single_model_name(name):
        return None
    asset = assets.get(name)
    if not asset or not asset.get("path"):
        return None
    cfg = asset.get("config")
    spec = specs.get(cfg) if cfg else None
    spec_engine = spec.get("engine") if isinstance(spec, dict) else None
    expected = (
        spec_engine
        or expected_engine_fn(asset["name"], asset["format"], asset.get("path"))
        or asset.get("expected_engine")
    )
    enabled, supported, unsupported_reason = trust_remote_code_state(
        asset,
        specs=specs,
        trusted_map=trusted_map,
        expected=expected,
        code_digest=code_digest,
    )
    canonical_path = os.path.realpath(expand_user(str(asset["path"])))
    return {
        "name": asset["name"],
        "path": asset["path"],
        "canonical_path": canonical_path,
        "config": cfg,
        "engine": expected,
        "role": asset.get("role"),
        "supported": supported,
        "unsupported_reason": unsupported_reason,
        "currently_enabled": enabled,
    }


def _capture_db_snapshot(db, canonical_path: str) -> dict | None:
    snapshot_fn = getattr(db, "snapshot_trust_remote_code", None)
    if snapshot_fn is not None:
        return snapshot_fn(canonical_path)
    existing = (db.get_trust_remote_code_map() or {}).get(canonical_path)
    return dict(existing) if isinstance(existing, dict) else None


def _restore_db_snapshot(db, target: dict, db_snapshot: dict | None) -> None:
    restore_fn = getattr(db, "restore_trust_remote_code", None)
    if restore_fn is not None:
        restore_fn(target["canonical_path"], db_snapshot)
        return
    if db_snapshot is None:
        db.set_trust_remote_code(
            target["canonical_path"],
            name=target["name"],
            enabled=False,
            code_digest=None,
        )
        return
    db.set_trust_remote_code(
        target["canonical_path"],
        name=str(db_snapshot.get("name") or target["name"]),
        enabled=True,
        code_digest=db_snapshot.get("code_digest"),
    )


def _rollback_apply_state(
    target: dict,
    *,
    db,
    config_gen,
    db_snapshot: dict | None,
    conf_snapshot: dict | None,
    db_written: bool,
    conf_attempted: bool,
    apply_exc: Exception,
    log,
) -> list[str]:
    failed_stages: list[str] = []
    if conf_attempted and config_gen is not None:
        restore_conf_fn = getattr(config_gen, "restore", None)
        if restore_conf_fn is not None:
            try:
                restore_conf_fn(conf_snapshot)
            except Exception as rb_exc:  # noqa: BLE001
                failed_stages.append("models_conf")
                if log is not None:
                    log.error(
                        "trust_remote_code_rollback_failed model=%s stage=models_conf error=%s",
                        target["name"],
                        f"{type(rb_exc).__name__}: {rb_exc}",
                    )
    if db_written:
        try:
            _restore_db_snapshot(db, target, db_snapshot)
        except Exception as rb_exc:  # noqa: BLE001
            failed_stages.append("plugin_db")
            if log is not None:
                log.error(
                    "trust_remote_code_rollback_failed model=%s stage=plugin_db error=%s",
                    target["name"],
                    f"{type(rb_exc).__name__}: {rb_exc}",
                )
    if not failed_stages and log is not None:
        log.warning(
            "trust_remote_code_apply_rolled_back model=%s apply_error=%s",
            target["name"],
            type(apply_exc).__name__,
        )
    return failed_stages


def apply_target_update(
    target: dict,
    *,
    enabled: bool,
    db,
    code_digest: ModelCodeDigestPort | None,
    config_gen,
    startup_dirs,
    refresh_detail=None,
    log=None,
) -> dict | None:
    """Validate digest binding, apply config atomically, and roll back on failure."""
    if enabled and not target["supported"]:
        raise ValueError(target["unsupported_reason"] or "unsupported_engine")
    bound_digest: str | None = None
    if enabled:
        if code_digest is None:
            raise ModelCodeDigestError("digest_adapter_unavailable")
        bound_digest = code_digest.compute(target["path"])

    db_snapshot = _capture_db_snapshot(db, target["canonical_path"])
    conf_snapshot_fn = getattr(config_gen, "snapshot", None) if config_gen else None
    conf_snapshot = conf_snapshot_fn() if conf_snapshot_fn is not None else None

    db_written = False
    conf_attempted = False
    try:
        db.set_trust_remote_code(
            target["canonical_path"],
            name=target["name"],
            enabled=bool(enabled),
            code_digest=bound_digest,
        )
        db_written = True
        if config_gen is not None:
            conf_attempted = True
            generated = config_gen.generate(models_dirs=startup_dirs, force=True)
            if not isinstance(generated, dict):
                raise RuntimeError("serve_config_generate_returned_empty")
        if refresh_detail is None:
            return None
        detail = refresh_detail(target["name"])
        if not isinstance(detail, dict):
            raise RuntimeError("trust_remote_code_detail_missing_after_apply")
        if bool(detail.get("trust_remote_code")) is not bool(enabled):
            raise RuntimeError("trust_remote_code_state_mismatch_after_apply")
        return detail
    except Exception as apply_exc:
        failed_stages = _rollback_apply_state(
            target,
            db=db,
            config_gen=config_gen,
            db_snapshot=db_snapshot,
            conf_snapshot=conf_snapshot,
            db_written=db_written,
            conf_attempted=conf_attempted,
            apply_exc=apply_exc,
            log=log,
        )
        if failed_stages:
            raise TrustRemoteCodeRollbackError(
                f"apply_failed:{type(apply_exc).__name__};rollback_failed:{','.join(failed_stages)}"
            ) from apply_exc
        raise
