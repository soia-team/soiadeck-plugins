"""Platform notification bridge for ios-simulator human takeover prompts."""

from __future__ import annotations

import logging
from typing import Any

from ._vendor.takeover_notifications_core import (
    BaseTakeoverNotificationBridge,
    DaemonHttpNotificationSinkCore,
    InMemoryNotificationSink,
    NotificationSink,
)
from ._vendor.plugin_protocol import validate_loopback_http_url as _validate_loopback_http_url

_LOG = logging.getLogger("ios_simulator.notifications")

DEFAULT_TAKEOVER_TYPE_ID = "ios-simulator.takeover-required"
DEFAULT_ROUTE_ID = "ai-workbench.sessions.open"
_ALLOWED_REASONS = frozenset({"login", "captcha", "payment", "agent_request", "manual", "permissions"})


def takeover_dedupe_key(session_id: str) -> str:
    """Return canonical dedupe_key shared by emit and resolve."""
    return f"ios-sim-takeover:{session_id}"


class DaemonHttpNotificationSink(DaemonHttpNotificationSinkCore):
    """Pure-stdlib loopback HTTP sink posting sanitized intents to the host notification API."""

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
        super().__init__(
            type_id=type_id,
            logger=_LOG,
            base_url=base_url,
            emit_url=emit_url,
            resolve_url=resolve_url,
            token=token,
            emit_path=emit_path,
            resolve_path=resolve_path,
            timeout_s=timeout_s,
            fail_open=fail_open,
        )

    @classmethod
    def from_env(
        cls,
        *,
        base_url: str = "",
        fail_open: bool = True,
    ) -> DaemonHttpNotificationSink | None:
        core = DaemonHttpNotificationSinkCore.from_env(
            type_id=DEFAULT_TAKEOVER_TYPE_ID,
            logger=_LOG,
            base_url=base_url,
            fail_open=fail_open,
        )
        if core is None:
            return None
        return cls(
            base_url=core._base_url,
            emit_url=core._emit_url or None,
            resolve_url=core._resolve_url or None,
            token=core._token or None,
            fail_open=core._fail_open,
        )


class TakeoverNotificationBridge(BaseTakeoverNotificationBridge):
    """Idempotent emit/resolve coordinator for simulator takeover notifications."""

    def __init__(
        self,
        *,
        sink: NotificationSink | None = None,
        type_id: str = DEFAULT_TAKEOVER_TYPE_ID,
        route_id: str = DEFAULT_ROUTE_ID,
    ) -> None:
        super().__init__(
            sink=sink,
            type_id=type_id,
            route_id=route_id,
            dedupe_prefix="ios-sim-takeover",
            allowed_reasons=_ALLOWED_REASONS,
        )
