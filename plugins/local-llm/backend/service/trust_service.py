"""Allow or withdraw one model's own code; nothing changes unless the host recorded it first."""

from __future__ import annotations

import logging

from ..adapters.platform_control import PlatformControl, PlatformUnavailableError
from ..adapters.serve_trust_guard import declaration_refusal
from ..domain.trust_remote_code import (
    canonical_model_digest,
    is_valid_single_model_name,
)
from ..errors import ApiError
from ..ports.model_code_digest import ModelCodeDigestError

_LOG = logging.getLogger("local_llm.trust")


class TrustService:
    def __init__(self, *, runtime, platform: PlatformControl, catalog):
        self._runtime = runtime
        self._platform = platform
        self._catalog = catalog

    def check(self, body: dict) -> dict:
        """Validate one request and return the model it names; every refusal is recorded."""
        name, enabled = body.get("name"), body.get("enabled")
        if set(body) - {"name", "enabled", "high_risk_confirmed"} or not isinstance(enabled, bool):
            raise ApiError("request.invalid_body", "Only name, enabled and high_risk_confirmed are accepted")
        if not is_valid_single_model_name(name):
            self._record("deny_invalid", str(name or "invalid"), "denied", "request.invalid_body")
            raise ApiError("request.invalid_body", "One model name is required", field="name", reason="invalid_model_name")
        if enabled and body.get("high_risk_confirmed") is not True:
            self._record("deny_unconfirmed", name, "denied", "request.invalid_body")
            raise ApiError(
                "request.invalid_body",
                "Running a model's own code has to be confirmed",
                field="high_risk_confirmed",
                reason="confirmation_required",
            )
        target = self._runtime.resolve_trust_remote_code_target(name)
        if target is None:
            self._record("deny_not_found", name, "denied", "resource.not_found")
            raise ApiError("resource.not_found", "No such model", resource="model", name=name)
        if enabled and not target["supported"]:
            self._record("deny_unsupported", name, "denied", "conflict.capability_unavailable", target["canonical_path"])
            raise ApiError(
                "conflict.capability_unavailable",
                "This model cannot run its own code in isolation",
                reason=target["unsupported_reason"],
                engine=target["engine"],
            )
        refusal = declaration_refusal(target["canonical_path"]) if enabled else None
        if refusal is not None:
            self._record("deny_unsupported", name, "denied", "conflict.capability_unavailable", target["canonical_path"])
            raise ApiError("conflict.capability_unavailable", str(refusal["error"]), reason=refusal["code"], model=name)
        return target

    def apply(self, target: dict, *, enabled: bool, key: str) -> dict:
        name, path = target["name"], target["canonical_path"]
        try:
            answer = self._platform.call(
                "audit", self._event("enable" if enabled else "disable", name, path, "allowed", None, key)
            )
        except PlatformUnavailableError as exc:
            raise ApiError("storage.control_unavailable", "The decision could not be recorded", reason=str(exc)) from exc
        try:
            if self._runtime.apply_trust_remote_code(name, enabled=enabled) is None:
                raise RuntimeError("model disappeared")
        except (ModelCodeDigestError, OSError, RuntimeError, ValueError) as exc:
            _LOG.warning("trust change failed: model=%s error=%s", name, type(exc).__name__)
            self._record("failed", name, "failed", "storage.control_unavailable", path)
            raise ApiError("storage.control_unavailable", "The change was not applied", reason="apply_failed") from exc
        return {
            "ok": True,
            "name": name,
            "trust_remote_code": enabled,
            "audit_seq": answer.get("audit_seq"),
            "model": self._catalog.detail(name, refresh=False),
        }

    @staticmethod
    def _event(action: str, name: str, path: str, outcome: str, error_code: str | None, key: str | None = None) -> dict:
        event = {
            "kind": "trust",
            "action": action,
            "model_name": name[:256],
            "model_digest": canonical_model_digest(path),
            "outcome": outcome,
        }
        if error_code:
            event["error_code"] = error_code
        if key:
            event["idempotency_key"] = key
        return event

    def _record(self, action: str, name: str, outcome: str, error_code: str, path: str | None = None) -> None:
        """Best effort: a refusal stands whether or not it could be recorded."""
        try:
            self._platform.call("audit", self._event(action, name, path or name, outcome, error_code))
        except PlatformUnavailableError as exc:
            _LOG.warning("refusal not recorded: action=%s reason=%s", action, exc)
