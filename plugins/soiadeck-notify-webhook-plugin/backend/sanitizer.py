"""Strict notification payload sanitizer: title and jump link only."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Mapping
import unicodedata

ALLOWED_EVENT_KINDS = frozenset({"needs_me", "turn_completed", "failure"})
MAX_TITLE_CHARS = 160
MAX_LINK_CHARS = 300
_WHITESPACE_RE = re.compile(r"\s+")
_LOCAL_PATH_RE = re.compile(
    r"(?:/Users/[A-Za-z0-9._-]+(?:/[^\s<>`\"']*)?"
    r"|/home/[A-Za-z0-9._-]+(?:/[^\s<>`\"']*)?"
    r"|[A-Za-z]:\\+[^\s<>`\"']*)"
)
_BEARER_TOKEN_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{6,}")
_SECRET_KV_RE = re.compile(
    r"(?i)\b(token|access_token|api_key|apikey|secret|password|passwd|auth_token|bot_token|webhook_token|signing_secret)"
    r"\s*([:=])\s*([^\s,;&\"'`<>]+)"
)
_PREFIXED_TOKEN_RE = re.compile(r"\b(?:sk|pk|ghp|gho|xox[baprs]|pat)-[A-Za-z0-9_-]{8,}\b")
_SENSITIVE_QUERY_RE = re.compile(
    r"([?&](?:token|access_token|api_key|apikey|secret|password|passwd|auth|auth_token|key|sig|signature)=)[^&#]*",
    re.IGNORECASE,
)
_DEFAULT_TITLES = {
    "needs_me": "Action Required in SoiaDeck",
    "turn_completed": "Turn Completed in SoiaDeck",
    "failure": "Task Failed in SoiaDeck",
}
_DEFAULT_JUMP_LINK = "#/desk/notifications"


@dataclass(frozen=True)
class SanitizedNotification:
    """Strictly minimized event containing only safe metadata, title, and jump link."""

    event_id: str
    notification_id: str
    event_kind: str
    type_id: str
    severity: str
    title: str
    jump_link: str
    created_at: int


def sanitize_title(raw_title: object, *, event_kind: str) -> str:
    """Strip control characters, local paths, credentials, and excessive length from title."""
    if not isinstance(raw_title, str):
        return _DEFAULT_TITLES.get(event_kind, _DEFAULT_TITLES["needs_me"])
    # Scrub paths before replacing backslashes so Windows paths stay intact for matching.
    path_scrubbed = _LOCAL_PATH_RE.sub("[path]", raw_title)
    cleaned_chars: list[str] = []
    for ch in path_scrubbed:
        if unicodedata.category(ch) == "Cc" or ch in "<>`\\":
            cleaned_chars.append(" ")
        else:
            cleaned_chars.append(ch)
    scrubbed = "".join(cleaned_chars)
    scrubbed = _BEARER_TOKEN_RE.sub("Bearer [redacted]", scrubbed)
    scrubbed = _SECRET_KV_RE.sub(r"\1\2[redacted]", scrubbed)
    scrubbed = _PREFIXED_TOKEN_RE.sub("[redacted]", scrubbed)
    collapsed = _WHITESPACE_RE.sub(" ", scrubbed).strip()
    if not collapsed:
        return _DEFAULT_TITLES.get(event_kind, _DEFAULT_TITLES["needs_me"])
    return collapsed[:MAX_TITLE_CHARS].rstrip()


def sanitize_jump_link(raw_link: object, *, app_base_url: str = "") -> str:
    """Return a clean relative hash route or base-prefixed HTTP jump link."""
    if not isinstance(raw_link, str):
        link = _DEFAULT_JUMP_LINK
    else:
        candidate = "".join(
            ch for ch in raw_link.strip() if unicodedata.category(ch) != "Cc"
        )
        candidate = _LOCAL_PATH_RE.sub("", candidate).strip()
        candidate = _SENSITIVE_QUERY_RE.sub(r"\1[redacted]", candidate)
        if candidate.startswith("#/"):
            link = candidate[:MAX_LINK_CHARS]
        elif candidate.startswith("/") and not candidate.startswith("//"):
            link = f"#{candidate}"[:MAX_LINK_CHARS]
        else:
            link = _DEFAULT_JUMP_LINK
    if app_base_url:
        return f"{app_base_url.rstrip('/')}/{link}"
    return link


def sanitize_outbound_payload(
    payload: Mapping[str, Any], *, app_base_url: str = ""
) -> SanitizedNotification | None:
    """Validate and project an incoming internal event into title + jump link only.

    Drops any extra fields such as session bodies, transcripts, prompts, or secrets.
    """
    if not isinstance(payload, Mapping):
        return None
    event_kind = str(payload.get("event_kind") or "").strip()
    if event_kind not in ALLOWED_EVENT_KINDS:
        return None
    notification_id = str(payload.get("notification_id") or "").strip()
    event_id = str(payload.get("event_id") or notification_id).strip()
    type_id = str(payload.get("type_id") or "").strip()
    if not notification_id or not event_id or not type_id:
        return None
    severity = str(payload.get("severity") or "info").strip()
    if severity not in {"info", "success", "warning", "critical"}:
        severity = "info"
    raw_ts = payload.get("created_at")
    created_at = int(raw_ts) if isinstance(raw_ts, int) and not isinstance(raw_ts, bool) else 0
    return SanitizedNotification(
        event_id=event_id[:128],
        notification_id=notification_id[:128],
        event_kind=event_kind,
        type_id=type_id[:160],
        severity=severity,
        title=sanitize_title(payload.get("title"), event_kind=event_kind),
        jump_link=sanitize_jump_link(payload.get("jump_link"), app_base_url=app_base_url),
        created_at=created_at,
    )
