"""Platform notification bridge for browser-host human takeover prompts."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import os
import threading
from typing import Any, Protocol
import urllib.error
import urllib.parse
import urllib.request

_LOG = logging.getLogger("browser_host.notifications")

DEFAULT_TAKEOVER_TYPE_ID = "browser-host.takeover-required"
DEFAULT_ROUTE_ID = "ai-workbench.sessions.open"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _validate_loopback_http_url(raw_url: str, *, field_name: str) -> str:
    """Require any configured notification callback URL to use plain HTTP on loopback."""
    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"{field_name} must not contain control characters")
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() != "http":
        raise ValueError(f"{field_name} must use http:// on a loopback host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{field_name} must not include URL credentials")
    host = (parsed.hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        raise ValueError(f"{field_name} must target a loopback host (127.0.0.1, localhost, or ::1)")
    return cleaned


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

    def __init__(
        self,
        *,
        base_url: str = "",
        emit_url: str | None = None,
        resolve_url: str | None = None,
        token: str | None = None,
        type_id: str = DEFAULT_TAKEOVER_TYPE_ID,
        emit_path: str = "/api/v1/platform/plugins/notifications/emit",
        resolve_path: str = "/api/v1/platform/plugins/notifications/resolve",
        timeout_s: float = 2.0,
        fail_open: bool = False,
    ) -> None:
        self._base_url = _validate_loopback_http_url(base_url.strip().rstrip("/"), field_name="base_url")
        self._emit_path = emit_path
        self._resolve_path = resolve_path
        self._type_id = type_id
        raw_emit = (emit_url or "").strip() or (f"{self._base_url}{emit_path}" if self._base_url else "")
        self._emit_url = _validate_loopback_http_url(raw_emit, field_name="emit_url")
        derived_resolve = ""
        if self._emit_url and not (resolve_url or "").strip():
            if self._emit_url.endswith("/emit"):
                derived_resolve = self._emit_url[:-5] + "/resolve"
            elif self._base_url:
                derived_resolve = f"{self._base_url}{resolve_path}"
        raw_resolve = (resolve_url or "").strip() or derived_resolve
        self._resolve_url = _validate_loopback_http_url(raw_resolve, field_name="resolve_url")
        self._token = (token or "").strip()
        self._timeout_s = timeout_s
        self._fail_open = fail_open

    @classmethod
    def from_env(
        cls,
        *,
        base_url: str = "",
        fail_open: bool = True,
    ) -> DaemonHttpNotificationSink | None:
        """Create HTTP sink from CLI flag and host-injected env vars when configured."""
        emit_url = os.environ.get("SOIADECK_NOTIFY_EMIT_URL", "").strip()
        resolve_url = os.environ.get("SOIADECK_NOTIFY_RESOLVE_URL", "").strip()
        token = os.environ.get("SOIADECK_NOTIFY_TOKEN", "").strip()
        clean_base = base_url.strip()
        if not emit_url and not clean_base:
            return None
        return cls(
            base_url=clean_base,
            emit_url=emit_url or None,
            resolve_url=resolve_url or None,
            token=token or None,
            fail_open=fail_open,
        )

    def _post_json(self, target_url: str, body: dict[str, Any]) -> None:
        if not target_url:
            return
        safe_url = _validate_loopback_http_url(target_url, field_name="target_url")
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        req = urllib.request.Request(
            safe_url,
            data=raw,
            method="POST",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=self._timeout_s) as resp:
                resp.read()
        except (urllib.error.URLError, OSError) as exc:
            if not self._fail_open:
                raise
            _LOG.warning("notification_delivery_skipped error=%s", type(exc).__name__)

    def emit(self, intent: dict[str, Any]) -> None:
        raw_args = intent.get("message_args")
        if not isinstance(raw_args, dict):
            raw_args = intent.get("params") if isinstance(intent.get("params"), dict) else {}
        payload: dict[str, Any] = {
            "type_id": str(intent.get("type_id") or self._type_id),
            "dedupe_key": str(intent.get("dedupe_key") or ""),
            "resource": dict(intent.get("resource") or {}) if isinstance(intent.get("resource"), dict) else {},
            "message_args": dict(raw_args),
        }
        self._post_json(self._emit_url, payload)

    def resolve(self, dedupe_key: str, *, resolution: str) -> None:
        del resolution
        self._post_json(
            self._resolve_url,
            {"type_id": self._type_id, "dedupe_key": dedupe_key},
        )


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
