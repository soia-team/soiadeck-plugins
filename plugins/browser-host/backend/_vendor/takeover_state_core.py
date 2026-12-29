"""Shared pure-stdlib takeover barrier primitives with counted waiter handoff."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re
import threading
import time
from typing import Any

MAX_INFLIGHT_SETTLE_SECONDS = 2.0

_SENSITIVE_TEXT_PATTERNS = (
    (re.compile(r"(?i)(password|passwd|pwd|otp|secret|token|cookie)\s*[:=]\s*\S+"), "[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+"), "[REDACTED]"),
)


class ControlState(str, Enum):
    """Per-session control ownership states."""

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


@dataclass
class InflightCallLease:
    """Tracks one in-flight atomic agent tool execution against preemption."""

    call_id: int
    tool_name: str
    epoch: int
    cancel_event: threading.Event = field(default_factory=threading.Event)


@dataclass
class PendingWaiter:
    """Per-caller outcome slot so concurrent handback waiters do not clobber each other."""

    outcome: str | None = None
    note: str | None = None

    @property
    def is_resolved(self) -> bool:
        return self.outcome in ("handed_back", "cancelled")


class WaiterBarrier:
    """Counted waiter barrier supporting concurrent await_human_handback callers."""

    def __init__(self) -> None:
        self.waiters: list[PendingWaiter] = []

    @property
    def count(self) -> int:
        return len(self.waiters)

    @property
    def active(self) -> bool:
        return bool(self.waiters)

    def register(self) -> PendingWaiter:
        waiter = PendingWaiter()
        self.waiters.append(waiter)
        return waiter

    def remove(self, waiter: PendingWaiter) -> None:
        try:
            self.waiters.remove(waiter)
        except ValueError:
            pass

    def resolve_all(self, outcome: str, note: str | None = None) -> int:
        count = 0
        for waiter in self.waiters:
            if waiter.outcome is None:
                waiter.outcome = outcome
                waiter.note = note
                count += 1
        return count


def await_barrier_locked(
    cond: threading.Condition,
    barrier: WaiterBarrier,
    *,
    timeout_seconds: float,
    on_timeout: Any | None = None,
    waiter: PendingWaiter | None = None,
) -> tuple[str, str | None]:
    """Wait on a counted barrier while holding cond's underlying lock."""
    deadline = time.monotonic() + max(0.05, float(timeout_seconds))
    active_waiter = waiter if waiter is not None else barrier.register()
    try:
        while True:
            if active_waiter.outcome in ("handed_back", "cancelled"):
                return active_waiter.outcome, active_waiter.note
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if on_timeout is not None:
                    on_timeout()
                return "timeout", None
            cond.wait(timeout=remaining)
    finally:
        barrier.remove(active_waiter)
