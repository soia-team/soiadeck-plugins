"""Control state machine, fail-closed tool barrier, and sanitized handback summary."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
import threading
import time
from typing import Any

from .errors import SimulatorError

MAX_INFLIGHT_SETTLE_SECONDS = 2.0

# Fail-closed takeover allowlist: during human_takeover and awaiting_human, only
# status queries and handback requests are permitted.
TAKEOVER_ALLOWED_TOOLS = frozenset(
    {
        "ios_sim_status",
        "ios_sim_request_human_takeover",
    }
)

_SENSITIVE_TEXT_PATTERNS = (
    (re.compile(r"(?i)(password|passwd|pwd|otp|secret|token|cookie)\s*[:=]\s*\S+"), "[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+"), "[REDACTED]"),
)


class ControlState(str, Enum):
    """Per-session simulator control ownership states."""

    IDLE = "idle"
    AGENT_ACTIVE = "agent_active"
    AWAITING_HUMAN = "awaiting_human"
    HUMAN_TAKEOVER = "human_takeover"


def scrub_text(text: str, *, limit: int = 240) -> str:
    """Redact credential-like tokens and normalize whitespace."""
    cleaned = text
    for pattern, repl in _SENSITIVE_TEXT_PATTERNS:
        cleaned = pattern.sub(repl, cleaned)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > limit:
        return cleaned[:limit] + "..."
    return cleaned


def build_sanitized_handback_summary(
    *,
    session_id: str,
    device_udid: str | None,
    device_name: str | None,
    os_version: str | None,
    orientation: str,
    appearance: str,
    recording: bool,
    human_note: str | None = None,
) -> dict[str, Any]:
    """Build a secret-free summary after human handback (no screenshots or credentials)."""
    summary: dict[str, Any] = {
        "session_id": session_id,
        "device_udid": device_udid,
        "device_name": scrub_text(device_name, limit=120) if device_name else None,
        "os_version": os_version,
        "orientation": orientation,
        "appearance": appearance,
        "recording": bool(recording),
    }
    if human_note is not None and human_note.strip():
        summary["human_note"] = scrub_text(human_note.strip(), limit=400)
    return summary


@dataclass
class InflightCallLease:
    """Tracks one in-flight atomic agent tool execution against takeover preemption."""

    call_id: int
    tool_name: str
    epoch: int
    cancel_event: threading.Event = field(default_factory=threading.Event)


@dataclass
class _SessionTakeoverState:
    session_id: str
    state: ControlState = ControlState.IDLE
    reason: str | None = None
    agent_action: str | None = None
    epoch: int = 0
    waiting_request: bool = False
    wait_outcome: str | None = None
    handback_note: str | None = None
    inflight: dict[int, InflightCallLease] = field(default_factory=dict)


class TakeoverStateMachine:
    """Thread-safe takeover barrier enforcing fail-closed control isolation."""

    def __init__(self, *, settle_timeout_s: float = MAX_INFLIGHT_SETTLE_SECONDS) -> None:
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._settle_timeout_s = max(0.05, min(float(settle_timeout_s), MAX_INFLIGHT_SETTLE_SECONDS))
        self._sessions: dict[str, _SessionTakeoverState] = {}
        self._next_call_id = 1
        self._logs: list[str] = []

    def _log(self, event: str, **fields: Any) -> None:
        pairs = " ".join(f"{k}={v}" for k, v in sorted(fields.items()) if v is not None)
        line = f"{event} {pairs}".strip()
        with self._lock:
            self._logs.append(line)
            if len(self._logs) > 300:
                del self._logs[:-300]

    @property
    def logs(self) -> list[str]:
        with self._lock:
            return list(self._logs)

    def _get_or_create(self, session_id: str) -> _SessionTakeoverState:
        rec = self._sessions.get(session_id)
        if rec is None:
            rec = _SessionTakeoverState(session_id=session_id)
            self._sessions[session_id] = rec
        return rec

    def snapshot_state(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            rec = self._get_or_create(session_id)
            return {
                "session_id": session_id,
                "control_state": rec.state.value,
                "control_reason": rec.reason,
                "agent_action": rec.agent_action,
                "epoch": rec.epoch,
                "waiting_request": rec.waiting_request,
            }

    def assert_human_input_allowed(self, session_id: str) -> None:
        """Allow manual input only in idle or human_takeover states."""
        with self._lock:
            rec = self._get_or_create(session_id)
            if rec.state in (ControlState.AGENT_ACTIVE, ControlState.AWAITING_HUMAN):
                raise SimulatorError(
                    "ios_simulator.takeover_required",
                    "Agent controls this simulator; take over before sending human input.",
                    http_status=409,
                    retryable=True,
                    details={"control_state": rec.state.value, "control_reason": rec.reason},
                )

    def begin_tool_execution(self, session_id: str, tool_name: str) -> InflightCallLease:
        """Enforce full barrier before letting an agent tool run."""
        with self._lock:
            rec = self._get_or_create(session_id)
            if tool_name not in TAKEOVER_ALLOWED_TOOLS and rec.state in (
                ControlState.HUMAN_TAKEOVER,
                ControlState.AWAITING_HUMAN,
            ):
                self._log("takeover_barrier_blocked", sid=session_id, tool=tool_name, state=rec.state.value)
                raise SimulatorError(
                    "ios_simulator.takeover_required",
                    "Human takeover is active; simulator control, screenshot, and log tools are blocked until handback.",
                    http_status=409,
                    retryable=True,
                    details={"control_state": rec.state.value, "control_reason": rec.reason},
                )
            if tool_name not in TAKEOVER_ALLOWED_TOOLS:
                if rec.state == ControlState.IDLE:
                    rec.state = ControlState.AGENT_ACTIVE
                rec.agent_action = tool_name
            call_id = self._next_call_id
            self._next_call_id += 1
            lease = InflightCallLease(call_id=call_id, tool_name=tool_name, epoch=rec.epoch)
            rec.inflight[call_id] = lease
            return lease

    def complete_tool_execution(self, session_id: str, lease: InflightCallLease) -> None:
        """Ensure an in-flight call cannot bypass a takeover started mid-execution."""
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is None:
                return
            rec.inflight.pop(lease.call_id, None)
            if not any(item.tool_name not in TAKEOVER_ALLOWED_TOOLS for item in rec.inflight.values()):
                if rec.agent_action == lease.tool_name:
                    rec.agent_action = None
            self._cond.notify_all()
            if lease.tool_name not in TAKEOVER_ALLOWED_TOOLS and (
                lease.cancel_event.is_set()
                or lease.epoch != rec.epoch
                or rec.state in (ControlState.HUMAN_TAKEOVER, ControlState.AWAITING_HUMAN)
            ):
                raise SimulatorError(
                    "ios_simulator.takeover_required",
                    "Execution preempted by human takeover before completion.",
                    http_status=409,
                    retryable=True,
                    details={"control_state": rec.state.value},
                )

    def _preempt_inflight_locked(self, rec: _SessionTakeoverState) -> None:
        rec.epoch += 1
        rec.agent_action = None
        for lease in rec.inflight.values():
            if lease.tool_name not in TAKEOVER_ALLOWED_TOOLS:
                lease.cancel_event.set()
        deadline = time.monotonic() + self._settle_timeout_s
        while any(l.tool_name not in TAKEOVER_ALLOWED_TOOLS for l in rec.inflight.values()):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._cond.wait(timeout=remaining)

    def trigger_awaiting_human(self, session_id: str, *, reason: str) -> bool:
        """Transition into awaiting_human; return True when newly entering."""
        with self._lock:
            rec = self._get_or_create(session_id)
            if rec.state == ControlState.HUMAN_TAKEOVER:
                return False
            newly_entered = rec.state != ControlState.AWAITING_HUMAN
            rec.state = ControlState.AWAITING_HUMAN
            rec.reason = scrub_text(reason, limit=120)
            self._preempt_inflight_locked(rec)
            self._cond.notify_all()
            self._log("takeover_awaiting_human", sid=session_id, reason=rec.reason)
            return newly_entered

    def enter_takeover(
        self,
        session_id: str,
        *,
        by: str = "button",
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Enter strict human_takeover and preempt any in-flight agent tool calls."""
        with self._lock:
            rec = self._get_or_create(session_id)
            rec.state = ControlState.HUMAN_TAKEOVER
            if reason is not None and reason.strip():
                rec.reason = scrub_text(reason.strip(), limit=120)
            elif rec.reason is None:
                rec.reason = "manual"
            self._preempt_inflight_locked(rec)
            self._cond.notify_all()
            self._log("takeover", sid=session_id, by=by)
            return self.snapshot_state(session_id)

    def handback(self, session_id: str, *, note: str | None = None) -> dict[str, Any]:
        """Return control from human_takeover or awaiting_human to agent_active."""
        with self._lock:
            rec = self._get_or_create(session_id)
            prev = rec.state
            rec.state = ControlState.AGENT_ACTIVE
            rec.reason = None
            rec.agent_action = None
            rec.handback_note = note
            if rec.waiting_request:
                rec.wait_outcome = "handed_back"
            self._cond.notify_all()
            self._log("handback", sid=session_id, prev=prev.value)
            return self.snapshot_state(session_id)

    def cancel_wait(self, session_id: str) -> dict[str, Any]:
        """Cancel a pending ios_sim_request_human_takeover barrier."""
        with self._lock:
            rec = self._get_or_create(session_id)
            if rec.waiting_request:
                rec.wait_outcome = "cancelled"
            if rec.state == ControlState.AWAITING_HUMAN:
                rec.state = ControlState.AGENT_ACTIVE
                rec.reason = None
            self._cond.notify_all()
            self._log("takeover_wait_cancelled", sid=session_id, state=rec.state.value)
            return self.snapshot_state(session_id)

    def await_human_handback(self, session_id: str, *, timeout_seconds: float = 300.0) -> tuple[str, str | None]:
        """Block until handback, cancel, or timeout."""
        deadline = time.monotonic() + max(0.05, float(timeout_seconds))
        with self._lock:
            rec = self._get_or_create(session_id)
            rec.waiting_request = True
            rec.wait_outcome = None
            rec.handback_note = None
            try:
                while True:
                    if rec.wait_outcome in ("handed_back", "cancelled"):
                        outcome = rec.wait_outcome
                        note = rec.handback_note
                        rec.handback_note = None
                        rec.wait_outcome = None
                        return outcome, note
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        if rec.state == ControlState.AWAITING_HUMAN:
                            rec.state = ControlState.AGENT_ACTIVE
                            rec.reason = None
                        self._log("takeover_wait_timeout", sid=session_id)
                        return "timeout", None
                    self._cond.wait(timeout=remaining)
            finally:
                rec.waiting_request = False

    def has_active_or_takeover_sessions(self) -> bool:
        with self._lock:
            for rec in self._sessions.values():
                if (
                    rec.state in (ControlState.AWAITING_HUMAN, ControlState.HUMAN_TAKEOVER)
                    or rec.waiting_request
                    or rec.inflight
                ):
                    return True
            return False

    def close_session(self, session_id: str) -> None:
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is not None:
                if rec.waiting_request:
                    rec.wait_outcome = "cancelled"
                rec.state = ControlState.IDLE
                rec.agent_action = None
                rec.inflight.clear()
                self._cond.notify_all()
                self._sessions.pop(session_id, None)
            self._log("takeover_session_closed", sid=session_id)
