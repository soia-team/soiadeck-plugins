"""MCP tool definitions and dispatcher protected by the takeover barrier."""

from __future__ import annotations

import json
import math
import threading
from typing import Any, Protocol

from .errors import SimulatorError
from .session_manager import SimulatorSessionManager
from .takeover_state import (
    ControlState,
    TakeoverStateMachine,
    build_sanitized_handback_summary,
)


class NotificationCoordinator(Protocol):
    def emit_takeover_required(self, session_id: str, *, reason: str) -> bool: ...

    def resolve_takeover_required(self, session_id: str, *, resolution: str = "handed_back") -> bool: ...


def ios_sim_tool_definitions() -> list[dict[str, Any]]:
    """Return all 11 iOS Simulator MCP tool schemas."""
    return [
        {
            "name": "ios_sim_list_devices",
            "description": "List available iOS/iPadOS simulators and their session ownership state.",
            "inputSchema": {
                "type": "object",
                "properties": {"refresh": {"type": "boolean", "default": False}},
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_boot",
            "description": "Acquire and boot an iOS simulator device for the current session.",
            "inputSchema": {
                "type": "object",
                "required": ["udid"],
                "properties": {"udid": {"type": "string", "minLength": 1}},
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_shutdown",
            "description": "Shut down the session's simulator or the specified UDID.",
            "inputSchema": {
                "type": "object",
                "properties": {"udid": {"type": "string"}},
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_screenshot",
            "description": "Capture a clamped PNG screenshot (max edge <= 1600px). Blocked during human takeover.",
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_tap",
            "description": "Tap normalized (x, y) coordinates on the simulator screen. Blocked during human takeover.",
            "inputSchema": {
                "type": "object",
                "required": ["x", "y"],
                "properties": {
                    "x": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "y": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_swipe",
            "description": "Swipe between normalized screen points. Blocked during human takeover.",
            "inputSchema": {
                "type": "object",
                "required": ["from_x", "from_y", "to_x", "to_y"],
                "properties": {
                    "from_x": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "from_y": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "to_x": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "to_y": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "duration_ms": {"type": "integer", "minimum": 50, "maximum": 5000, "default": 250},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_type",
            "description": "Copy text via simctl pbcopy and paste into the active simulator input. Blocked during human takeover.",
            "inputSchema": {
                "type": "object",
                "required": ["text"],
                "properties": {
                    "text": {"type": "string"},
                    "submit": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_action",
            "description": "Execute a simulator action (home, lock, rotate, appearance, open_url, launch_app, terminate_app). Blocked during human takeover.",
            "inputSchema": {
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["home", "lock", "rotate", "appearance", "open_url", "launch_app", "terminate_app"],
                    },
                    "appearance": {"type": "string", "enum": ["light", "dark"]},
                    "orientation": {"type": "string", "enum": ["portrait", "landscape"]},
                    "url": {"type": "string"},
                    "bundle_id": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_logs",
            "description": "Read bounded simulator unified logs with allowlisted parameters. Blocked during human takeover.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "last": {"type": "string", "default": "30s"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100},
                    "predicate": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_status",
            "description": "Query current simulator session state and takeover status. Allowed during human takeover.",
            "inputSchema": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
        {
            "name": "ios_sim_request_human_takeover",
            "description": "Pause automation, emit a takeover notification, and wait for human handback with a sanitized summary.",
            "inputSchema": {
                "type": "object",
                "required": ["reason"],
                "properties": {
                    "reason": {"type": "string", "minLength": 1},
                    "timeout_seconds": {"type": "number", "minimum": 0.05, "maximum": 1800, "default": 300},
                },
                "additionalProperties": False,
            },
        },
    ]


class IosSimMcpDispatcher:
    """Dispatches all 11 iOS Simulator MCP tools under strict takeover barriers."""

    def __init__(
        self,
        *,
        manager: SimulatorSessionManager,
        takeover: TakeoverStateMachine,
        notifications: NotificationCoordinator | None = None,
    ) -> None:
        self._manager = manager
        self._takeover = takeover
        self._notifications = notifications
        self._logs: list[str] = []
        self._log_lock = threading.Lock()

    def _log(self, event: str, **fields: Any) -> None:
        pairs = " ".join(f"{k}={v}" for k, v in sorted(fields.items()) if v is not None)
        line = f"{event} {pairs}".strip()
        with self._log_lock:
            self._logs.append(line)
            if len(self._logs) > 300:
                del self._logs[:-300]

    @property
    def logs(self) -> list[str]:
        with self._log_lock:
            return list(self._logs)

    def list_tools(self) -> list[dict[str, Any]]:
        return ios_sim_tool_definitions()

    def _require_str(self, args: dict[str, Any], key: str) -> str:
        val = args.get(key)
        if not isinstance(val, str) or not val.strip():
            raise SimulatorError("request.invalid_payload", f"Argument '{key}' must be a non-empty string.", http_status=400)
        return val.strip()

    def _require_number(self, args: dict[str, Any], key: str, *, default: float | None = None) -> float:
        if key not in args or args[key] is None:
            if default is not None:
                return float(default)
            raise SimulatorError("request.invalid_payload", f"Argument '{key}' is required and must be a number.", http_status=400)
        val = args[key]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            raise SimulatorError("request.invalid_payload", f"Argument '{key}' must be a finite number.", http_status=400)
        return float(val)

    def _require_int(self, args: dict[str, Any], key: str, *, default: int) -> int:
        if key not in args or args[key] is None:
            return int(default)
        val = args[key]
        if isinstance(val, bool) or not isinstance(val, int):
            raise SimulatorError("request.invalid_payload", f"Argument '{key}' must be an integer.", http_status=400)
        return int(val)

    def call_tool(self, session_id: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(arguments or {})
        try:
            if tool_name == "ios_sim_request_human_takeover":
                return self._handle_request_takeover(session_id, args)

            lease = self._takeover.begin_tool_execution(session_id, tool_name)
            if tool_name not in ("ios_sim_status",):
                self._manager.publish_session_state(session_id)
            try:
                payload = self._dispatch_inner(session_id, tool_name, args, lease.cancel_event)
            finally:
                self._takeover.complete_tool_execution(session_id, lease)
                if tool_name not in ("ios_sim_status",):
                    self._manager.publish_session_state(session_id)
            return payload
        except SimulatorError as exc:
            self._log("mcp_tool_error", sid=session_id, tool=tool_name, code=exc.code)
            return exc.to_mcp_result()

    def _dispatch_inner(
        self,
        session_id: str,
        tool_name: str,
        args: dict[str, Any],
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        if tool_name == "ios_sim_list_devices":
            res = self._manager.list_devices(refresh=bool(args.get("refresh", False)))
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, count=len(res.get("devices", [])))
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "structuredContent": res, "isError": False}

        if tool_name == "ios_sim_status":
            res = self._manager.get_session_state(session_id)
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name)
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "structuredContent": res, "isError": False}

        if tool_name == "ios_sim_boot":
            udid = self._require_str(args, "udid")
            res = self._manager.device_operation(session_id, action="boot", udid=udid)
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name)
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "structuredContent": res, "isError": False}

        if tool_name == "ios_sim_shutdown":
            udid = args.get("udid") if isinstance(args.get("udid"), str) and args["udid"].strip() else None
            res = self._manager.device_operation(session_id, action="shutdown", udid=udid)
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name)
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "structuredContent": res, "isError": False}

        if tool_name == "ios_sim_screenshot":
            res = self._manager.capture_screenshot(session_id)
            if cancel_event.is_set():
                raise SimulatorError("ios_simulator.takeover_required", "Screenshot cancelled by human takeover.", http_status=409, retryable=True)
            meta = {
                "mime_type": res["mime_type"],
                "width": res["width"],
                "height": res["height"],
                "filename": res["filename"],
            }
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, w=res["width"], h=res["height"])
            return {
                "content": [
                    {"type": "image", "data": res["data_b64"], "mimeType": res["mime_type"]},
                    {"type": "text", "text": json.dumps(meta, ensure_ascii=False)},
                ],
                "structuredContent": meta,
                "isError": False,
            }

        if tool_name == "ios_sim_tap":
            x = self._require_number(args, "x")
            y = self._require_number(args, "y")
            res = self._manager.agent_tap(session_id, x, y)
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name)
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "structuredContent": res, "isError": False}

        if tool_name == "ios_sim_swipe":
            from_x = self._require_number(args, "from_x")
            from_y = self._require_number(args, "from_y")
            to_x = self._require_number(args, "to_x")
            to_y = self._require_number(args, "to_y")
            duration_ms = self._require_int(args, "duration_ms", default=250)
            res = self._manager.agent_swipe(session_id, from_x, from_y, to_x, to_y, duration_ms)
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name)
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "structuredContent": res, "isError": False}

        if tool_name == "ios_sim_type":
            text = args.get("text")
            if not isinstance(text, str):
                raise SimulatorError("request.invalid_payload", "Argument 'text' must be a string.", http_status=400)
            res = self._manager.agent_type(session_id, text, submit=bool(args.get("submit", False)))
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, char_len=len(text))
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "structuredContent": res, "isError": False}

        if tool_name == "ios_sim_action":
            res = self._manager.handle_device_action(session_id, args, from_agent=True)
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, action=args.get("action"))
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "structuredContent": res, "isError": False}

        if tool_name == "ios_sim_logs":
            res = self._manager.read_logs(
                session_id,
                last=args.get("last") if isinstance(args.get("last"), str) else "30s",
                limit=args.get("limit", 100),
                predicate=args.get("predicate") if isinstance(args.get("predicate"), str) else None,
            )
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, count=res.get("count"))
            return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "structuredContent": res, "isError": False}

        raise SimulatorError("method_not_found", f"Unknown tool: {tool_name}", http_status=404, details={"tool": tool_name})

    def _handle_request_takeover(self, session_id: str, args: dict[str, Any]) -> dict[str, Any]:
        reason = self._require_str(args, "reason")
        timeout_seconds = max(0.05, min(1800.0, self._require_number(args, "timeout_seconds", default=300.0)))
        # Register the waiter before publishing state so an early handback cannot be missed.
        _newly_entered, waiter = self._takeover.begin_awaiting_human_wait(session_id, reason=reason)
        awaited = False
        try:
            if self._notifications is not None and not waiter.is_resolved:
                self._notifications.emit_takeover_required(session_id, reason=reason)
            self._manager.publish_session_state(session_id)
            self._log("takeover_request_waiting", sid=session_id)
            awaited = True
            outcome, handback_note = self._takeover.await_human_handback(
                session_id,
                timeout_seconds=timeout_seconds,
                waiter=waiter,
            )
        finally:
            if not awaited:
                self._takeover.release_handback_waiter(session_id, waiter)
        if self._notifications is not None and outcome in ("handed_back", "cancelled"):
            self._notifications.resolve_takeover_required(session_id, resolution=outcome)
        self._manager.publish_session_state(session_id)

        if outcome == "handed_back":
            state = self._manager.get_session_state(session_id)
            summary = build_sanitized_handback_summary(
                session_id=session_id,
                device_udid=state.get("device_udid"),
                device_name=state.get("device_name"),
                os_version=state.get("os_version"),
                orientation=str(state.get("orientation") or "portrait"),
                appearance=str(state.get("appearance") or "light"),
                recording=bool(state.get("recording")),
                human_note=handback_note,
            )
            out = {
                "status": "handed_back",
                "control_state": ControlState.AGENT_ACTIVE.value,
                "summary": summary,
            }
            return {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "structuredContent": out, "isError": False}

        if outcome == "cancelled":
            raise SimulatorError(
                "ios_simulator.takeover_cancelled",
                "Human takeover request was cancelled before handback.",
                http_status=409,
                retryable=True,
                details={"session_id": session_id, "outcome": outcome},
            )
        raise SimulatorError(
            "ios_simulator.timeout",
            "Timed out waiting for human takeover handback.",
            http_status=504,
            retryable=True,
            details={"session_id": session_id, "outcome": outcome},
        )
