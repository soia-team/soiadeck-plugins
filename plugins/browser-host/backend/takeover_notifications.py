"""Platform notification bridge for browser-host human takeover prompts."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import threading
from typing import Any, Protocol
import urllib.error
import urllib.request

DEFAULT_TAKEOVER_TYPE_ID = "browser-host.takeover_required"
DEFAULT_ROUTE_ID = "ai-workbench.sessions.open"


def takeover_dedupe_key(session_id: str) -> str:
    """Return canonical dedupe_key shared by emit and resolve."""
    return f"browser-takeover:{session_id}"


class NotificationSink(Protocol):
    """Transport abstraction for emitting and resolving platform notifications."""

    def emit(self, intent: dict[str, Any]) -> None: ...

    def resolve(self, dedupe_key: str, *, resolution: str) -> None: ...


@dataclass
class InMemoryNotificationSink:
    """Thread-safe in-memory notification sink preserving active/resolved state for tests."""

    active: dict[str, dict[str, Any]] = field(default_factory=dict)
    events: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    _lock: threading.RLock = field(default_factory=threading.RLock)

    def emit(self, intent: dict[str, Any]) -> None:
        with self._lock:
            dedupe_key = str(intent["dedupe_key"])
            prev = self.active.get(dedupe_key)
            count = (int(prev["occurrence_count"]) + 1) if prev is not None else 1
            record = dict(intent)
            record["state"] = "active"
            record["unread"] = True
            record["occurrence_count"] = count
            self.active[dedupe_key] = record
            self.events.append(("emit", dict(record)))

    def resolve(self, dedupe_key: str, *, resolution: str) -> None:
        with self._lock:
            removed = self.active.pop(dedupe_key, None)
            self.events.append(("resolve", {"dedupe_key": dedupe_key, "resolution": resolution, "was_active": removed is not None}))


class DaemonHttpNotificationSink:
    """Pure-stdlib loopback HTTP sink posting sanitized intents to a local notification endpoint."""

    def __init__(self, *, base_url: str, emit_path: str = "/api/v1/platform/notifications/emit", resolve_path: str = "/api/v1/platform/notifications/resolve", timeout_s: float = 2.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._emit_path = emit_path
        self._resolve_path = resolve_path
        self._timeout_s = timeout_s

    def _post_json(self, path: str, body: dict[str, Any]) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{self._base_url}{path}",
            data=raw,
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        with urllib.request.urlopen(req, timeout=self._timeout_s) as resp:
            resp.read()

    def emit(self, intent: dict[str, Any]) -> None:
        self._post_json(self._emit_path, intent)

    def resolve(self, dedupe_key: str, *, resolution: str) -> None:
        self._post_json(self._resolve_path, {"dedupe_key": dedupe_key, "resolution": resolution})


class TakeoverNotificationBridge:
    """Idempotent emit/resolve coordinator for browser takeover notifications."""

    def __init__(
        self,
        *,
        sink: NotificationSink | None = None,
        type_id: str = DEFAULT_TAKEOVER_TYPE_ID,
        route_id: str = DEFAULT_ROUTE_ID,
    ) -> None:
        self._sink: NotificationSink = sink if sink is not None else InMemoryNotificationSink()
        self._type_id = type_id
        self._route_id = route_id
        self._lock = threading.RLock()
        self._active_sessions: set[str] = set()
        self._logs: list[str] = []

    def _log(self, event: str, **fields: Any) -> None:
        pairs = " ".join(f"{k}={v}" for k, v in sorted(fields.items()) if v is not None)
        line = f"{event} {pairs}".strip()
        with self._lock:
            self._logs.append(line)
            if len(self._logs) > 200:
                del self._logs[:-200]

    @property
    def sink(self) -> NotificationSink:
        """Expose configured notification sink."""
        return self._sink

    @property
    def logs(self) -> list[str]:
        """Return safe English notification lifecycle logs without page data."""
        with self._lock:
            return list(self._logs)

    def emit_takeover_required(self, session_id: str, *, reason: str) -> bool:
        """Emit browser takeover notification idempotently if not already active."""
        safe_reason = reason if reason in {"login", "captcha", "payment", "agent_request", "manual"} else "agent_request"
        dedupe_key = takeover_dedupe_key(session_id)
        intent = {
            "type_id": self._type_id,
            "dedupe_key": dedupe_key,
            "needs_action": True,
            "route_id": self._route_id,
            "resource": {"kind": "session", "id": session_id},
            "params": {"reason": safe_reason},
        }
        with self._lock:
            already_active = session_id in self._active_sessions
            if already_active:
                self._log("takeover_notification_deduped", sid=session_id, reason=safe_reason)
                return False
            self._sink.emit(intent)
            self._active_sessions.add(session_id)
            self._log("takeover_notification_emitted", sid=session_id, reason=safe_reason)
            return True

    def resolve_takeover_required(self, session_id: str, *, resolution: str = "handed_back") -> bool:
        """Resolve an active takeover notification idempotently."""
        dedupe_key = takeover_dedupe_key(session_id)
        with self._lock:
            was_active = session_id in self._active_sessions
            if not was_active:
                self._log("takeover_notification_resolve_noop", sid=session_id)
                return False
            self._sink.resolve(dedupe_key, resolution=resolution)
            self._active_sessions.discard(session_id)
            self._log("takeover_notification_resolved", sid=session_id, resolution=resolution)
            return True
