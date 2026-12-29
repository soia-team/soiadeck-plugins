"""Control state machine, full tool barrier, and sanitized handback summary."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
import math
import os
from pathlib import Path
import re
import threading
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ._vendor.takeover_state_core import (
    InflightCallLease,
    MAX_INFLIGHT_SETTLE_SECONDS,
    PendingWaiter,
    WaiterBarrier,
    await_barrier_locked,
)
from .mcp_errors import BrowserToolError

DEFAULT_TAKEOVER_WAIT_SECONDS = 0.0
# Keep synchronous waits below typical 30s MCP client timeouts.
MAX_TAKEOVER_WAIT_SECONDS = 20.0

# Fail-closed takeover allowlist: during HUMAN_TAKEOVER and AWAITING_HUMAN, only
# handback requests and pure status queries (no screenshots or DOM reads) are allowed.
TAKEOVER_ALLOWED_TOOLS = frozenset(
    {
        "browser_request_human_takeover",
        "browser_get_status",
        "browser_takeover_status",
    }
)

SENSITIVE_PATH_HINTS = (
    "/login",
    "/signin",
    "/sign-in",
    "/auth",
    "/oauth",
    "/sso",
    "/mfa",
    "/2fa",
    "/otp",
    "/captcha",
    "/challenge",
    "/checkout",
    "/payment",
    "/pay",
)

SENSITIVE_QUERY_KEYS = frozenset(
    {
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "code",
        "password",
        "passwd",
        "pwd",
        "secret",
        "session",
        "session_id",
        "sessionid",
        "sid",
        "cookie",
        "set-cookie",
        "auth",
        "authorization",
        "api_key",
        "apikey",
        "csrf",
        "jwt",
    }
)

SENSITIVE_DEBUG_KEYS = frozenset(
    {
        "cookie",
        "set-cookie",
        "authorization",
        "proxy-authorization",
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "api_key",
        "apikey",
        "x-api-key",
        "x-auth-token",
        "x-csrf-token",
        "session",
        "session_id",
        "sessionid",
        "sid",
        "otp",
        "cvv",
        "private_key",
    }
)

_SENSITIVE_TEXT_PATTERNS = (
    (re.compile(r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]+"), "[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+"), "[REDACTED]"),
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|otp|secret|access_token|refresh_token|id_token|token|api[-_]?key|set-cookie|cookie|authorization|session(?:_?id)?|sid)\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;\"']+)"
        ),
        "[REDACTED]",
    ),
)


class ControlState(str, Enum):
    """Per-session browser control ownership states."""

    IDLE = "idle"
    AGENT_ACTIVE = "agent_active"
    AWAITING_HUMAN = "awaiting_human"
    HUMAN_TAKEOVER = "human_takeover"


_PASSWORD_AUTOCOMPLETE_HINTS = ("password", "one-time-code")
_PAYMENT_AUTOCOMPLETE_HINTS = ("cc-number", "cc-csc", "cc-exp")


def is_multiline_element(elem: dict[str, Any]) -> bool:
    """Return True for textarea, contenteditable, or aria-multiline controls."""
    if elem.get("multiline") is True or elem.get("contenteditable") is True:
        return True
    if str(elem.get("tag", "")).lower() == "textarea":
        return True
    return str(elem.get("aria_multiline", "")).lower() == "true"


def detect_sensitive_reason(
    *,
    url: str = "",
    title: str = "",
    elements: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
) -> str | None:
    """Return a bounded takeover reason token if the page indicates login, CAPTCHA, or payment."""
    parsed = urlsplit(url)
    path_lower = (parsed.path or "").lower()
    title_lower = title.lower()

    if any(hint in path_lower for hint in ("/captcha", "/challenge")) or any(
        word in title_lower for word in ("captcha", "verify you are human", "challenge", "验证码")
    ):
        return "captcha"
    if any(hint in path_lower for hint in ("/checkout", "/payment", "/pay")) or any(
        word in title_lower for word in ("payment", "checkout", "pay now", "支付", "收银台")
    ):
        return "payment"
    if any(hint in path_lower for hint in ("/login", "/signin", "/sign-in", "/auth", "/oauth", "/sso", "/mfa", "/2fa", "/otp")) or any(
        word in title_lower for word in ("sign in", "log in", "login", "authenticate", "登录")
    ):
        return "login"

    for elem in elements:
        role = str(elem.get("role", "")).lower()
        input_type = str(elem.get("input_type") or elem.get("type") or "").lower()
        autocomplete = str(elem.get("autocomplete", "")).lower()
        name_lower = str(elem.get("name", "")).lower()
        if (
            input_type == "password"
            or any(tok in autocomplete for tok in _PASSWORD_AUTOCOMPLETE_HINTS)
            or "password" in name_lower
            or "密码" in name_lower
        ):
            return "login"
        if role in ("captcha", "challenge") or "captcha" in name_lower or "验证码" in name_lower:
            return "captcha"
        if (
            any(tok in autocomplete for tok in _PAYMENT_AUTOCOMPLETE_HINTS)
            or "cvv" in name_lower
            or "card number" in name_lower
            or "银行卡" in name_lower
        ):
            return "payment"
    return None


def sanitize_url(url: str) -> str:
    """Strip userinfo, sensitive query values, and fragments from a URL before returning to Agent."""
    if not url:
        return "about:blank"
    parsed = urlsplit(url)
    if parsed.scheme in ("about", "data", "blob"):
        return f"{parsed.scheme}:redacted" if parsed.scheme != "about" else url
    netloc = parsed.netloc
    if "@" in netloc:
        netloc = netloc.split("@", 1)[1]
    filtered_q = [
        (k, "REDACTED" if k.lower() in SENSITIVE_QUERY_KEYS else v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
    ]
    return urlunsplit((parsed.scheme, netloc, parsed.path, urlencode(filtered_q), ""))


def _scrub_text(text: str, *, limit: int = 240) -> str:
    cleaned = text
    for pattern, repl in _SENSITIVE_TEXT_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > limit:
        return cleaned[:limit] + "..."
    return cleaned


def sanitize_debug_text(text: str, *, limit: int = 512) -> str:
    """Redact credentials, cookies, and bearer tokens from debug output and cap length."""
    return _scrub_text(str(text), limit=limit)


def _is_sensitive_key(key: str) -> bool:
    norm = key.strip().lower().replace("_", "-")
    raw = key.strip().lower()
    return raw in SENSITIVE_DEBUG_KEYS or norm in SENSITIVE_DEBUG_KEYS


def sanitize_debug_value(
    value: Any,
    *,
    max_depth: int = 5,
    max_items: int = 50,
    max_str_len: int = 512,
    max_bytes: int = 16384,
) -> tuple[Any, bool]:
    """Return a JSON-serializable, redacted, and size-bounded copy plus truncation flag."""
    truncated = False

    def _walk(item: Any, depth: int) -> Any:
        nonlocal truncated
        if item is None or isinstance(item, (bool, int)):
            return item
        if isinstance(item, float):
            return item if math.isfinite(item) else str(item)
        if isinstance(item, str):
            scrubbed = sanitize_debug_text(item, limit=max_str_len)
            if len(item) > max_str_len:
                truncated = True
            return scrubbed
        if depth >= max_depth:
            truncated = True
            return "[TRUNCATED]"
        if isinstance(item, (list, tuple)):
            out_list: list[Any] = []
            for idx, child in enumerate(item):
                if idx >= max_items:
                    truncated = True
                    break
                out_list.append(_walk(child, depth + 1))
            return out_list
        if isinstance(item, dict):
            out_dict: dict[str, Any] = {}
            for idx, (k, v) in enumerate(item.items()):
                if idx >= max_items:
                    truncated = True
                    break
                key_str = sanitize_debug_text(str(k), limit=120)
                if _is_sensitive_key(str(k)):
                    out_dict[key_str] = "[REDACTED]"
                else:
                    out_dict[key_str] = _walk(v, depth + 1)
            return out_dict
        return sanitize_debug_text(repr(item), limit=max_str_len)

    normalized = _walk(value, 0)
    encoded = json.dumps(normalized, ensure_ascii=False).encode("utf-8")
    if len(encoded) > max_bytes:
        truncated = True
        preview = encoded[: max(0, max_bytes - 32)].decode("utf-8", errors="ignore")
        normalized = preview + "...[TRUNCATED]"
    return normalized, truncated


def sanitize_network_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Project only safe network metadata fields; drop headers, cookies, and request bodies."""
    failed = bool(entry.get("failed", False))
    duration_raw = entry.get("duration_ms")
    duration_ms: float | None = None
    if isinstance(duration_raw, (int, float)) and not isinstance(duration_raw, bool) and math.isfinite(float(duration_raw)):
        duration_ms = round(max(0.0, float(duration_raw)), 1)
    status_raw = entry.get("status", 0)
    status = int(status_raw) if isinstance(status_raw, (int, float)) and not isinstance(status_raw, bool) else 0
    out: dict[str, Any] = {
        "request_id": sanitize_debug_text(str(entry.get("request_id", "")), limit=80),
        "url": sanitize_url(str(entry.get("url", ""))),
        "method": sanitize_debug_text(str(entry.get("method", "GET")).upper(), limit=16),
        "status": status,
        "resource_type": sanitize_debug_text(str(entry.get("resource_type", "Other")), limit=32),
        "duration_ms": duration_ms,
        "failed": failed,
    }
    if failed and entry.get("error_text"):
        out["error_text"] = sanitize_debug_text(str(entry.get("error_text")), limit=160)
    return out


def sanitize_element_for_agent(elem: dict[str, Any]) -> dict[str, Any]:
    """Return an accessible element dict with password inputs and credential values stripped."""
    role = str(elem.get("role", "generic"))
    name = str(elem.get("name", ""))
    input_type = str(elem.get("input_type") or elem.get("type") or "").lower()
    autocomplete = str(elem.get("autocomplete", "")).lower()
    is_secret = (
        input_type == "password"
        or any(tok in autocomplete for tok in _PASSWORD_AUTOCOMPLETE_HINTS)
        or any(tok in autocomplete for tok in _PAYMENT_AUTOCOMPLETE_HINTS)
        or any(tok in name.lower() for tok in ("password", "passcode", "otp", "secret", "cvv", "密码", "验证码"))
    )
    out: dict[str, Any] = {
        "ref": str(elem.get("ref", "")),
        "role": role,
        "name": _scrub_text(name, limit=120),
    }
    if elem.get("disabled") is True:
        out["disabled"] = True
    if is_multiline_element(elem):
        out["multiline"] = True
    if "value" in elem and elem["value"] is not None:
        out["value"] = "[REDACTED]" if is_secret else _scrub_text(str(elem["value"]), limit=120)
    return out


def build_sanitized_handback_summary(
    *,
    session_id: str,
    page_id: str | None,
    url: str,
    title: str,
    elements: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
    human_note: str | None = None,
) -> dict[str, Any]:
    """Build a secret-free summary after human handback: no cookies, passwords, or screenshots."""
    sanitized_elements = [sanitize_element_for_agent(item) for item in elements[:30]]
    summary: dict[str, Any] = {
        "session_id": session_id,
        "page_id": page_id,
        "url": sanitize_url(url),
        "title": _scrub_text(title, limit=160),
        "visible_elements_count": len(sanitized_elements),
        "visible_elements": sanitized_elements,
    }
    if human_note is not None and human_note.strip():
        summary["human_note"] = _scrub_text(human_note.strip(), limit=400)
    return summary


@dataclass
class _SessionTakeoverState:
    session_id: str
    state: ControlState = ControlState.IDLE
    reason: str | None = None
    active_page_id: str | None = None
    epoch: int = 0
    barrier: WaiterBarrier = field(default_factory=WaiterBarrier)
    handback_note: str | None = None
    pending_submit_grant: tuple[str, str] | None = None
    had_human_takeover: bool = False
    inflight: dict[int, InflightCallLease] = field(default_factory=dict)


class TakeoverStateMachine:
    """Thread-safe takeover barrier enforcing fail-closed read/screenshot/write isolation."""

    def __init__(
        self,
        *,
        settle_timeout_s: float = MAX_INFLIGHT_SETTLE_SECONDS,
        profiles_root: Path | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._settle_timeout_s = max(0.05, min(float(settle_timeout_s), MAX_INFLIGHT_SETTLE_SECONDS))
        self._profiles_root = Path(profiles_root) if profiles_root is not None else None
        self._sessions: dict[str, _SessionTakeoverState] = {}
        self._takeover_sessions: set[str] = set()
        self._tainted_profiles: set[str] = set()
        self._next_call_id = 1
        self._logs: list[str] = []

    def _taint_marker_path(self, profile_id: str = "default") -> Path | None:
        if self._profiles_root is None:
            return None
        safe_profile = "".join(ch for ch in profile_id if ch.isalnum() or ch in ("-", "_")) or "default"
        return self._profiles_root / safe_profile / ".human-takeover-taint"

    def _mark_human_takeover_locked(self, session_id: str, *, profile_id: str = "default") -> None:
        rec = self._get_or_create(session_id)
        rec.had_human_takeover = True
        self._takeover_sessions.add(session_id)
        self._tainted_profiles.add(profile_id)
        marker = self._taint_marker_path(profile_id)
        if marker is not None:
            try:
                marker.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                try:
                    os.write(fd, b"1\n")
                finally:
                    os.close(fd)
            except OSError:
                pass

    def is_evaluate_disabled(self, session_id: str, *, profile_id: str = "default") -> bool:
        """Return True if this session or profile has ever undergone human takeover."""
        with self._lock:
            if session_id in self._takeover_sessions or profile_id in self._tainted_profiles:
                return True
            rec = self._sessions.get(session_id)
            if rec is not None and rec.had_human_takeover:
                return True
            marker = self._taint_marker_path(profile_id)
            if marker is not None and marker.exists():
                self._tainted_profiles.add(profile_id)
                return True
            return False

    def _log(self, event: str, **fields: Any) -> None:
        pairs = " ".join(f"{k}={v}" for k, v in sorted(fields.items()) if v is not None)
        line = f"{event} {pairs}".strip()
        with self._lock:
            self._logs.append(line)
            if len(self._logs) > 300:
                del self._logs[:-300]

    @property
    def logs(self) -> list[str]:
        """Return safe English state-transition logs without URLs, titles, or secrets."""
        with self._lock:
            return list(self._logs)

    def _get_or_create(self, session_id: str) -> _SessionTakeoverState:
        rec = self._sessions.get(session_id)
        if rec is None:
            rec = _SessionTakeoverState(session_id=session_id)
            self._sessions[session_id] = rec
        return rec

    def snapshot_state(self, session_id: str) -> dict[str, Any]:
        """Return current control state snapshot for UI SSE state events or assertions."""
        with self._lock:
            rec = self._get_or_create(session_id)
            return {
                "session_id": session_id,
                "state": rec.state.value,
                "reason": rec.reason,
                "active_page_id": rec.active_page_id,
                "epoch": rec.epoch,
                "waiting_request": rec.barrier.active,
                "waiting_count": rec.barrier.count,
            }

    def mark_agent_active(self, session_id: str, *, page_id: str | None = None) -> None:
        """Promote an idle session to agent_active if not in human takeover."""
        with self._lock:
            rec = self._get_or_create(session_id)
            if rec.state == ControlState.IDLE:
                rec.state = ControlState.AGENT_ACTIVE
            if page_id is not None:
                rec.active_page_id = page_id

    def begin_tool_execution(
        self,
        session_id: str,
        tool_name: str,
        *,
        page_id: str | None = None,
    ) -> InflightCallLease:
        """Enforce full read/screenshot/write barrier before letting an agent tool run."""
        with self._lock:
            rec = self._get_or_create(session_id)
            if tool_name not in TAKEOVER_ALLOWED_TOOLS and rec.state == ControlState.HUMAN_TAKEOVER:
                self._log("takeover_barrier_blocked", sid=session_id, tool=tool_name, state=rec.state.value)
                raise BrowserToolError(
                    "user_takeover",
                    "Human takeover is active; all browser reads, screenshots, and writes are blocked until handback.",
                    retryable=True,
                    details={"page_id": page_id or rec.active_page_id, "state": rec.state.value},
                )
            if tool_name not in TAKEOVER_ALLOWED_TOOLS and rec.state == ControlState.AWAITING_HUMAN:
                self._log("takeover_barrier_blocked", sid=session_id, tool=tool_name, state=rec.state.value)
                raise BrowserToolError(
                    "user_takeover",
                    "Browser session is awaiting human intervention; wait for handback before continuing.",
                    retryable=True,
                    details={
                        "page_id": page_id or rec.active_page_id,
                        "state": rec.state.value,
                        "reason": rec.reason,
                    },
                )
            if rec.state == ControlState.IDLE and tool_name == "browser_open":
                rec.state = ControlState.AGENT_ACTIVE
            call_id = self._next_call_id
            self._next_call_id += 1
            lease = InflightCallLease(call_id=call_id, tool_name=tool_name, epoch=rec.epoch)
            rec.inflight[call_id] = lease
            return lease

    def complete_tool_execution(self, session_id: str, lease: InflightCallLease) -> None:
        """Ensure an in-flight step cannot bypass a takeover that began during execution."""
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is None:
                return
            rec.inflight.pop(lease.call_id, None)
            self._cond.notify_all()
            if lease.tool_name not in TAKEOVER_ALLOWED_TOOLS and (
                lease.cancel_event.is_set()
                or lease.epoch != rec.epoch
                or rec.state in (ControlState.HUMAN_TAKEOVER, ControlState.AWAITING_HUMAN)
            ):
                raise BrowserToolError(
                    "user_takeover",
                    "Execution preempted by human takeover before completion.",
                    retryable=True,
                    details={"page_id": rec.active_page_id, "state": rec.state.value},
                )

    def _preempt_inflight_locked(self, rec: _SessionTakeoverState) -> None:
        rec.epoch += 1
        for lease in rec.inflight.values():
            if lease.tool_name not in TAKEOVER_ALLOWED_TOOLS:
                lease.cancel_event.set()
        deadline = time.monotonic() + self._settle_timeout_s
        while any(l.tool_name not in TAKEOVER_ALLOWED_TOOLS for l in rec.inflight.values()):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._cond.wait(timeout=remaining)

    def trigger_awaiting_human(
        self,
        session_id: str,
        *,
        reason: str,
        page_id: str | None = None,
    ) -> bool:
        """Transition into awaiting_human; return True when newly awaiting human intervention."""
        with self._lock:
            rec = self._get_or_create(session_id)
            if page_id is not None:
                rec.active_page_id = page_id
            if rec.state == ControlState.HUMAN_TAKEOVER:
                return False
            newly_entered = rec.state != ControlState.AWAITING_HUMAN
            rec.state = ControlState.AWAITING_HUMAN
            rec.reason = reason
            rec.pending_submit_grant = None
            self._preempt_inflight_locked(rec)
            self._cond.notify_all()
            self._log("takeover_awaiting_human", sid=session_id, reason=reason, by="signal")
            return newly_entered

    def enter_takeover(
        self,
        session_id: str,
        *,
        by: str = "button",
        reason: str | None = None,
        page_id: str | None = None,
    ) -> dict[str, Any]:
        """Enter strict human_takeover and preempt any in-flight agent tool calls."""
        with self._lock:
            rec = self._get_or_create(session_id)
            if page_id is not None:
                rec.active_page_id = page_id
            rec.state = ControlState.HUMAN_TAKEOVER
            rec.pending_submit_grant = None
            self._mark_human_takeover_locked(session_id)
            if reason is not None:
                rec.reason = reason
            elif rec.reason is None:
                rec.reason = "manual"
            self._preempt_inflight_locked(rec)
            self._cond.notify_all()
            self._log("takeover", sid=session_id, page_id=rec.active_page_id, by=by)
            return self.snapshot_state(session_id)

    def handback(self, session_id: str, *, note: str | None = None) -> dict[str, Any]:
        """Return control from human_takeover/awaiting_human to agent_active."""
        with self._lock:
            rec = self._get_or_create(session_id)
            prev = rec.state
            if prev in (ControlState.HUMAN_TAKEOVER, ControlState.AWAITING_HUMAN):
                self._mark_human_takeover_locked(session_id)
            rec.state = ControlState.AGENT_ACTIVE
            rec.reason = None
            rec.handback_note = note
            # Plain handback never implicitly authorizes form submission.
            rec.pending_submit_grant = None
            rec.barrier.resolve_all("handed_back", note)
            self._cond.notify_all()
            self._log("handback", sid=session_id, page_id=rec.active_page_id, prev=prev.value)
            return self.snapshot_state(session_id)

    def cancel_wait(self, session_id: str) -> dict[str, Any]:
        """Cancel all pending browser_request_human_takeover wait barriers."""
        with self._lock:
            rec = self._get_or_create(session_id)
            rec.pending_submit_grant = None
            rec.barrier.resolve_all("cancelled", None)
            if rec.state == ControlState.AWAITING_HUMAN:
                rec.state = ControlState.AGENT_ACTIVE
                rec.reason = None
            self._cond.notify_all()
            self._log("takeover_wait_cancelled", sid=session_id, state=rec.state.value)
            return self.snapshot_state(session_id)

    def begin_awaiting_human_wait(
        self,
        session_id: str,
        *,
        reason: str,
        page_id: str | None = None,
    ) -> tuple[bool, PendingWaiter]:
        """Atomically enter awaiting_human and register a waiter to avoid lost handback wakeups."""
        with self._lock:
            rec = self._get_or_create(session_id)
            if page_id is not None:
                rec.active_page_id = page_id
            waiter = rec.barrier.register()
            if rec.state == ControlState.HUMAN_TAKEOVER:
                return False, waiter
            newly_entered = rec.state != ControlState.AWAITING_HUMAN
            rec.state = ControlState.AWAITING_HUMAN
            rec.reason = reason
            rec.pending_submit_grant = None
            self._preempt_inflight_locked(rec)
            self._cond.notify_all()
            self._log("takeover_awaiting_human", sid=session_id, reason=reason, by="signal")
            return newly_entered, waiter

    def release_handback_waiter(self, session_id: str, waiter: PendingWaiter) -> None:
        """Remove a pre-registered waiter if awaiting_human_handback is never entered."""
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is not None:
                rec.barrier.remove(waiter)

    def await_human_handback(
        self,
        session_id: str,
        *,
        timeout_seconds: float = DEFAULT_TAKEOVER_WAIT_SECONDS,
        waiter: PendingWaiter | None = None,
    ) -> tuple[str, str | None]:
        """Wait up to a capped interval on the counted barrier, or return awaiting_human without blocking when timeout_seconds <= 0."""
        with self._lock:
            rec = self._get_or_create(session_id)
            clamped = max(0.0, min(float(timeout_seconds), MAX_TAKEOVER_WAIT_SECONDS))
            if clamped <= 0.0:
                if waiter is not None:
                    rec.barrier.remove(waiter)
                return "awaiting_human", None

            def _on_timeout() -> None:
                if rec.state == ControlState.AWAITING_HUMAN:
                    rec.state = ControlState.AGENT_ACTIVE
                    rec.reason = None
                self._log("takeover_wait_timeout", sid=session_id)

            return await_barrier_locked(
                self._cond,
                rec.barrier,
                timeout_seconds=clamped,
                on_timeout=_on_timeout,
                waiter=waiter,
            )

    def has_active_or_takeover_sessions(self) -> bool:
        """Return True while any session is awaiting human, in takeover, waiting, or running a tool."""
        with self._lock:
            for rec in self._sessions.values():
                if (
                    rec.state in (ControlState.AWAITING_HUMAN, ControlState.HUMAN_TAKEOVER)
                    or rec.barrier.active
                    or rec.inflight
                ):
                    return True
            return False

    def grant_submit_once(
        self,
        session_id: str,
        *,
        page_id: str,
        ref: str,
        note: str | None = None,
    ) -> dict[str, Any]:
        """Grant a single-use host-controlled approval to submit one target element."""
        clean_page = page_id.strip() if isinstance(page_id, str) else ""
        clean_ref = ref.strip() if isinstance(ref, str) else ""
        if not clean_page or not clean_ref:
            raise BrowserToolError(
                "invalid_argument",
                "approve_submit requires non-empty 'page_id' and 'ref'.",
                details={"field": "page_id" if not clean_page else "ref"},
            )
        with self._lock:
            rec = self._get_or_create(session_id)
            if rec.state == ControlState.HUMAN_TAKEOVER or (
                rec.state == ControlState.AWAITING_HUMAN and rec.reason != "form_submit"
            ):
                raise BrowserToolError(
                    "user_takeover",
                    "Cannot approve form submit while a sensitive or manual takeover barrier is active.",
                    retryable=False,
                    details={"state": rec.state.value, "reason": rec.reason},
                )
            rec.pending_submit_grant = (clean_page, clean_ref)
            rec.active_page_id = clean_page
            if rec.state == ControlState.AWAITING_HUMAN and rec.reason == "form_submit":
                rec.state = ControlState.AGENT_ACTIVE
                rec.reason = None
            if note is not None:
                rec.handback_note = note
            self._cond.notify_all()
            self._log("submit_grant_issued", sid=session_id, page_id=clean_page, ref=clean_ref)
            return self.snapshot_state(session_id)

    def consume_submit_grant(self, session_id: str, *, page_id: str, ref: str) -> bool:
        """Atomically consume a matching single-use submit approval, returning True if present."""
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is None or rec.pending_submit_grant != (page_id, ref):
                return False
            rec.pending_submit_grant = None
            self._log("submit_grant_consumed", sid=session_id, page_id=page_id, ref=ref)
            return True

    def close_session(self, session_id: str) -> None:
        """Release all waiting barriers and drop state for a closed workbench session."""
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is not None:
                rec.pending_submit_grant = None
                rec.barrier.resolve_all("cancelled", None)
                rec.state = ControlState.IDLE
                rec.inflight.clear()
                self._cond.notify_all()
                self._sessions.pop(session_id, None)
            self._log("takeover_session_closed", sid=session_id)
