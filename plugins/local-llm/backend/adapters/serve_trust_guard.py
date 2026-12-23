"""Refuse a launch that would run a model's own code without a matching permission."""

from __future__ import annotations

import os

from ..domain.launch_command import model_arguments, runs_model_code
from ..domain.trust_remote_code import digests_match, is_valid_code_digest
from ..ports.model_code_digest import ModelCodeDigestError
from ..runtime_context import expand_user
from .model_code_digest import compute_model_code_digest
from .persistence.model_repository import get_trust_remote_code_map


def _rejection(code: str, message: str) -> dict[str, object]:
    return {"error": message, "code": code, "requires_reconfirmation": True}


class ServeTrustGuardAdapter:
    def verify_start_allowed(self, entry: dict, argv: list[str]) -> dict[str, object] | None:
        """Judge the arguments that will be executed, not the text they were written as."""
        trusting = entry.get("trust_remote_code") is True or runs_model_code(argv)
        try:
            trusted = get_trust_remote_code_map() or {}
        except Exception:  # noqa: BLE001 fail closed when the store is unavailable
            if not trusting:
                return None
            return _rejection("security.trust_remote_code_unverified", "The permission record cannot be read")

        path = expand_user(str(entry["path"]))
        canonical = os.path.realpath(path)
        permission = trusted.get(canonical)
        allowed = isinstance(permission, dict) and permission.get("enabled") is True
        if not trusting and not allowed:
            return None
        if not allowed:
            return _rejection(
                "security.trust_remote_code_not_authorized", "This model may not run its own code until it is confirmed"
            )
        if trusting:
            named = model_arguments(argv)
            if not named or any(os.path.realpath(item) != canonical for item in named):
                return _rejection(
                    "security.trust_remote_code_path_mismatch", "The command names a model other than the confirmed one"
                )
        expected = permission.get("code_digest")
        if not is_valid_code_digest(expected):
            return _rejection("security.trust_remote_code_digest_missing", "The permission has no content digest")
        try:
            live = compute_model_code_digest(path)
        except (ModelCodeDigestError, OSError):
            return _rejection("security.trust_remote_code_digest_unreadable", "The model's files cannot be checked")
        if not digests_match(expected, live):
            return _rejection(
                "security.trust_remote_code_digest_mismatch", "The model's files changed after they were confirmed"
            )
        return None
