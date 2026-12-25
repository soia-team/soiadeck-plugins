"""Zero-I/O policy rules for per-model trust_remote_code isolation and audit tags."""

from __future__ import annotations

import hashlib
import hmac
import re

CODE_DIGEST_PREFIX = "sha256:"
_CODE_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_UNSAFE_MODEL_NAMES = frozenset({"*", "all", "global", "default"})
_SAFE_SUBJECT_CHARS = re.compile(r"[^\w./:@-]+")


class TrustRemoteCodeRollbackError(RuntimeError):
    """Raised fail-closed when rollback after a failed trust_remote_code apply fails."""


def is_valid_code_digest(value: object) -> bool:
    """Return whether a persisted or computed model code digest is well-formed."""
    return isinstance(value, str) and bool(_CODE_DIGEST_RE.fullmatch(value))


def digests_match(expected: object, actual: object) -> bool:
    """Verify two code digests in constant time; fail closed on missing or invalid values."""
    if not is_valid_code_digest(expected) or not is_valid_code_digest(actual):
        return False
    return hmac.compare_digest(str(expected), str(actual))


def evaluate_trust_remote_code_support(
    *,
    engine: str | None,
    asset_role: str | None,
    has_draft: bool,
    config: str | None,
) -> tuple[bool, str | None]:
    """Return whether a model runs in a single-model isolated engine supporting opt-in."""
    if not config:
        return False, "no_launch_config"
    if asset_role == "needs_omlx" or engine == "omlx":
        return False, "shared_omlx_process"
    if has_draft or engine == "dflash":
        return False, "draft_paired_engine"
    if engine != "mlx_lm" or asset_role != "main":
        return False, "unsupported_engine"
    return True, None


def is_valid_single_model_name(name: object) -> bool:
    """Reject empty, global, wildcard, or path-traversal model identifiers."""
    if not isinstance(name, str):
        return False
    stripped = name.strip()
    if not stripped or stripped != name:
        return False
    if stripped.lower() in _UNSAFE_MODEL_NAMES:
        return False
    if "\x00" in stripped or "\\" in stripped:
        return False
    if any(part in ("", ".", "..") for part in stripped.split("/")):
        return False
    return True


def canonical_model_digest(canonical_path: str) -> str:
    """Return a fixed-width digest of a canonical model directory path."""
    return hashlib.sha256(canonical_path.encode("utf-8", errors="replace")).hexdigest()[
        :12
    ]


def format_audit_subject(action: str, model_name: str, canonical_path: str) -> str:
    """Format a bounded, local-path-free audit subject string."""
    safe_action = _SAFE_SUBJECT_CHARS.sub("_", str(action or "unknown")).strip("_")
    safe_name = _SAFE_SUBJECT_CHARS.sub("_", str(model_name or "unknown")).strip("_")
    digest = canonical_model_digest(canonical_path or str(model_name or ""))
    prefix = f"trust_remote_code:{safe_action}:"
    suffix = f":{digest}"
    max_name = max(1, 512 - len(prefix) - len(suffix))
    return f"{prefix}{safe_name[:max_name]}{suffix}"
