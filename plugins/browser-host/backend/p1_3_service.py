"""Coordinated P1-3 browser-host service combining MCP, takeover barrier, UDS, and notifications."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from .mcp_errors import BrowserToolError
from .mcp_token_uds import (
    BrowserHostUdsServer,
    InMemoryTokenStore,
    create_workbench_provider_hooks,
)
from .mcp_tools import BrowserPageEngine, InMemoryStubPageEngine, McpToolDispatcher
from .takeover_notifications import (
    DEFAULT_ROUTE_ID,
    DEFAULT_TAKEOVER_TYPE_ID,
    NotificationSink,
    TakeoverNotificationBridge,
)
from .takeover_state import TakeoverStateMachine


class P13BrowserService:
    """Single-owner orchestrator for Phase 1 MCP tools, takeover state barrier, and notifications."""

    def __init__(
        self,
        *,
        engine: BrowserPageEngine | None = None,
        notification_sink: NotificationSink | None = None,
        notification_type_id: str = DEFAULT_TAKEOVER_TYPE_ID,
        route_id: str = DEFAULT_ROUTE_ID,
        is_enabled: Callable[[], bool] | None = None,
        settle_timeout_s: float = 2.0,
        socket_dir: Path | None = None,
        socket_path: Path | None = None,
        bridge_token: str = "",
        on_session_state_change: Callable[[str, dict[str, Any]], None] | None = None,
        submit_confirmer: Callable[[str, str, str, str], bool] | None = None,
        profiles_root: Path | None = None,
    ) -> None:
        self.engine: BrowserPageEngine = engine if engine is not None else InMemoryStubPageEngine()
        self.takeover = TakeoverStateMachine(
            settle_timeout_s=settle_timeout_s,
            profiles_root=profiles_root,
        )
        self.notifications = TakeoverNotificationBridge(
            sink=notification_sink,
            type_id=notification_type_id,
            route_id=route_id,
        )
        self.dispatcher = McpToolDispatcher(
            engine=self.engine,
            takeover=self.takeover,
            notifications=self.notifications,
            on_session_state_change=on_session_state_change,
            submit_confirmer=submit_confirmer,
        )
        self.token_store = InMemoryTokenStore()
        self.uds_server = BrowserHostUdsServer(
            dispatcher=self.dispatcher,
            token_store=self.token_store,
            is_enabled=is_enabled,
            socket_dir=socket_dir,
            socket_path=socket_path,
            bridge_token=bridge_token,
        )

    def start_uds(self) -> str:
        """Start the local 0600 UDS MCP gate server."""
        return self.uds_server.start()

    def stop(self) -> None:
        """Stop UDS server and revoke all in-memory tokens."""
        self.uds_server.stop()

    def workbench_hooks(
        self,
    ) -> tuple[
        Callable[[str, str, str], list[dict[str, Any]]],
        Callable[[str, str, str, str, dict[str, Any]], dict[str, Any]],
    ]:
        """Return (tool_list_provider, tool_handler) compatible with WorkbenchMcpProvider."""
        return create_workbench_provider_hooks(self.dispatcher)

    def control(
        self,
        session_id: str,
        *,
        action: str,
        note: str | None = None,
        reason: str | None = None,
        page_id: str | None = None,
        ref: str | None = None,
        by: str = "button",
    ) -> dict[str, Any]:
        """Handle explicit human takeover, handback, wait cancellation, or single-use submit approval."""
        if action == "takeover":
            state = self.takeover.enter_takeover(session_id, by=by, reason=reason, page_id=page_id)
            effective_reason = str(state.get("reason") or "manual")
            self.notifications.emit_takeover_required(session_id, reason=effective_reason)
            return state
        if action == "handback":
            state = self.takeover.handback(session_id, note=note)
            self.notifications.resolve_takeover_required(session_id, resolution="handed_back")
            return state
        if action == "cancel_wait":
            state = self.takeover.cancel_wait(session_id)
            self.notifications.resolve_takeover_required(session_id, resolution="cancelled")
            return state
        if action == "approve_submit":
            state = self.takeover.grant_submit_once(
                session_id,
                page_id=page_id or "",
                ref=ref or "",
                note=note,
            )
            self.notifications.resolve_takeover_required(session_id, resolution="submit_approved")
            return state
        raise BrowserToolError("invalid_argument", f"Unsupported control action: {action}", details={"action": action})

    def close_session(self, session_id: str) -> None:
        """Clean up session tokens, takeover barriers, and open notifications."""
        self.token_store.revoke_session(session_id)
        self.takeover.close_session(session_id)
        self.notifications.resolve_takeover_required(session_id, resolution="session_closed")

    def health_status(self) -> dict[str, Any]:
        """Return local health payload without leaking session data or secrets."""
        return {
            "state": "ready",
            "plugin_id": "browser-host",
            "capabilities": ["browser-host.mcp", "browser-host.takeover"],
        }

    def collected_logs(self) -> list[str]:
        """Return combined sanitized English logs for assertions."""
        return self.takeover.logs + self.dispatcher.logs + self.notifications.logs + self.uds_server.logs
