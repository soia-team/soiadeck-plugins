"""Pre-launch trust_remote_code digest verification adapter."""

from __future__ import annotations

import json
import os

from ..domain.trust_remote_code import digests_match, is_valid_code_digest
from ..ports.model_code_digest import ModelCodeDigestError
from ..ports.serve_config import ServeConfigPort
from ..runtime_context import current, expand_user
from .model_code_digest import compute_model_code_digest
from .persistence.model_repository import get_trust_remote_code_map


def _rejection(code: str, message: str) -> dict[str, object]:
    return {
        "error": message,
        "code": code,
        "requires_reconfirmation": True,
    }


def _read_conf_entry(config: str) -> tuple[dict | None, bool, dict[str, object] | None]:
    conf_path = current().models_conf
    if not conf_path.exists():
        return None, False, None
    try:
        doc = json.loads(conf_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return (
            None,
            True,
            _rejection(
                "security.trust_remote_code_unverified",
                "Unable to verify model startup configuration; reconfirmation required.",
            ),
        )
    if not isinstance(doc, dict):
        return (
            None,
            True,
            _rejection(
                "security.trust_remote_code_unverified",
                "Invalid model startup configuration; reconfirmation required.",
            ),
        )
    for item in doc.get("configs") or []:
        if not isinstance(item, dict):
            continue
        if (item.get("config") or "").strip() != config:
            continue
        cmd_tokens = str(item.get("cmd") or "").split()
        conf_trc = (item.get("trust_remote_code") is True) or (
            "--trust-remote-code" in cmd_tokens
        )
        return item, conf_trc, None
    return None, False, None


class ServeTrustGuardAdapter:
    """Adapter implementing ModelServingTrustPort before a model starts."""

    def __init__(self, serve: ServeConfigPort | None = None) -> None:
        self._serve = serve

    def _model_path_for(self, config: str, conf_entry: dict | None) -> str | None:
        if isinstance(conf_entry, dict) and conf_entry.get("path"):
            return str(conf_entry["path"])
        if self._serve is not None:
            try:
                specs = self._serve.specs() or {}
            except Exception:  # noqa: BLE001
                specs = {}
            spec = specs.get(config) if isinstance(specs, dict) else None
            if isinstance(spec, dict) and spec.get("model"):
                return str(spec["model"])
        return None

    def verify_start_allowed(self, config: str) -> dict[str, object] | None:
        """Verify live directory SHA-256 against stored opt-in before model launch."""
        conf_entry, conf_trc, conf_err = _read_conf_entry(config)
        if conf_err is not None:
            return conf_err
        model_path = self._model_path_for(config, conf_entry)
        if not model_path:
            if conf_trc:
                return _rejection(
                    "security.trust_remote_code_unverified",
                    "Missing model path for trust_remote_code startup verification.",
                )
            return None

        try:
            trusted_map = get_trust_remote_code_map() or {}
        except Exception:  # noqa: BLE001 - fail closed when store is unavailable
            if conf_trc:
                return _rejection(
                    "security.trust_remote_code_unverified",
                    "Unable to read trust_remote_code authorization record.",
                )
            return None

        raw_expanded = expand_user(model_path)
        canonical = os.path.realpath(raw_expanded)
        entry = trusted_map.get(canonical) if isinstance(trusted_map, dict) else None
        has_enabled_entry = isinstance(entry, dict) and entry.get("enabled") is True
        if not conf_trc and not has_enabled_entry:
            return None

        if not has_enabled_entry:
            return _rejection(
                "security.trust_remote_code_not_authorized",
                "Model is not authorized for trust_remote_code; confirmation required.",
            )
        expected_digest = entry.get("code_digest")
        if not is_valid_code_digest(expected_digest):
            return _rejection(
                "security.trust_remote_code_digest_missing",
                "trust_remote_code record lacks a valid content digest; reconfirmation required.",
            )
        try:
            live_digest = compute_model_code_digest(raw_expanded)
        except (ModelCodeDigestError, OSError):
            return _rejection(
                "security.trust_remote_code_digest_unreadable",
                "Unable to hash model directory for trust_remote_code verification.",
            )
        if not digests_match(expected_digest, live_digest):
            return _rejection(
                "security.trust_remote_code_digest_mismatch",
                "Model files changed after trust_remote_code confirmation; startup blocked.",
            )
        return None
