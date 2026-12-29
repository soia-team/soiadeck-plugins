"""Normalized input forwarding, takeover/handback control, and 4-item context hit-test."""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from .cdp_channel import CdpCommandError, CdpTimeoutError, CdpTransportPort

_LOG = logging.getLogger("browser_host.session.control")

VALID_MODES = frozenset({"idle", "agent_active", "awaiting_human", "human_takeover"})
MOUSE_ACTIONS = frozenset({"click", "dblclick", "move", "down", "up", "wheel"})
KEY_ACTIONS = frozenset({"key", "keydown", "keyup", "text", "paste"})
NAV_ACTIONS = frozenset({"nav_back", "nav_forward", "nav_reload", "nav_stop"})
TAKEOVER_REQUIRED_CODE = "browser.takeover_required"
MAX_TEXT_LEN = 4096
MAX_LINK_LEN = 8192

_HIT_TEST_JS = """(x, y) => {
  const sel = window.getSelection ? String(window.getSelection() || '') : '';
  const el = document.elementFromPoint(x, y);
  const tag = el && el.tagName ? el.tagName.toLowerCase() : '';
  const editable = Boolean(
    el && (tag === 'textarea' || (tag === 'input' && !/^(button|submit|reset|checkbox|radio|file)$/i.test(el.type || '')) || el.isContentEditable)
  );
  const link = el && el.closest ? el.closest('a[href]') : null;
  const href = link ? String(link.getAttribute('href') || '') : '';
  const absHref = link && link.href ? String(link.href) : href;
  return { has_selection: sel.trim().length > 0, can_paste: editable, link_url: absHref || null };
}"""


def sanitize_http_link(raw_url: str | None) -> str | None:
    """Allow only http/https links without userinfo; block javascript:/file:/data:."""
    if not isinstance(raw_url, str):
        return None
    cleaned = raw_url.strip()
    if not cleaned or len(cleaned) > MAX_LINK_LEN or any(c in cleaned for c in ("\r", "\n", "\x00")):
        return None
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https"):
        return None
    if parts.username is not None or parts.password is not None or not parts.hostname:
        return None
    return urlunsplit((parts.scheme.lower(), parts.netloc, parts.path, parts.query, parts.fragment))


@dataclass
class BrowserSessionState:
    session_id: str
    mode: str = "idle"
    url: str = "about:blank"
    title: str = ""
    can_go_back: bool = False
    can_go_forward: bool = False
    viewport_width: int = 1280
    viewport_height: int = 800
    cdp_session_id: str | None = None
    profile_id: str = "default"
    wait_reason: str | None = None
    handback_note: str | None = None
    evicted_full_url: str | None = None
    error_code: str = ""
    error_url: str = ""
    error_exemptable: bool = False
    updated_at: int = field(default_factory=lambda: int(time.time()))

    def to_state_event(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "session_id": self.session_id,
            "mode": self.mode,
            "url": self.url,
            "title": self.title,
            "can_go_back": self.can_go_back,
            "can_go_forward": self.can_go_forward,
            "can_back": self.can_go_back,
            "can_forward": self.can_go_forward,
            "viewport": {"width": self.viewport_width, "height": self.viewport_height},
            "wait_reason": self.wait_reason,
            "error_code": self.error_code,
            "error_url": self.error_url if self.error_code else "",
            "error_exemptable": self.error_exemptable if self.error_code else False,
            "updated_at": self.updated_at,
        }
        return payload


class SessionRegistry:
    """Thread-safe session state store shared across stream, input, and clear handlers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, BrowserSessionState] = {}

    def get(self, session_id: str) -> BrowserSessionState | None:
        with self._lock:
            return self._sessions.get(session_id)

    def get_or_create(self, session_id: str, **defaults: Any) -> BrowserSessionState:
        with self._lock:
            st = self._sessions.get(session_id)
            if st is None:
                st = BrowserSessionState(session_id=session_id, **defaults)
                self._sessions[session_id] = st
            return st

    def all_sessions(self) -> list[BrowserSessionState]:
        with self._lock:
            return list(self._sessions.values())


def _error_payload(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {
        "code": code,
        "error": {"code": code, "message": message, **extra},
    }


def _norm_coord(raw: Any, axis: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError(f"Coordinate {axis} must be numeric")
    val = float(raw)
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        raise ValueError(f"Coordinate {axis} must be within [0, 1]")
    return val


class InputControlService:
    """Handle normalized input forwarding, takeover/handback, and context-menu queries."""

    def __init__(
        self,
        transport: CdpTransportPort,
        registry: SessionRegistry,
        *,
        on_state_change: Callable[[str, dict[str, Any]], None] | None = None,
        on_handback: Callable[[BrowserSessionState, str | None], None] | None = None,
        on_cancel_wait: Callable[[BrowserSessionState], None] | None = None,
    ) -> None:
        self._cdp = transport
        self._registry = registry
        self._on_state_change = on_state_change
        self._on_handback = on_handback
        self._on_cancel_wait = on_cancel_wait
        self._lock = threading.Lock()

    def _emit_state(self, state: BrowserSessionState) -> None:
        if self._on_state_change is not None:
            self._on_state_change(state.session_id, state.to_state_event())

    def handle_input(self, session_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        state = self._registry.get(session_id)
        if state is None:
            return 404, _error_payload("resource.not_found", "Unknown browser session")

        with self._lock:
            if state.mode != "human_takeover":
                _LOG.info("input_rejected_not_takeover session=%s mode=%s", session_id, state.mode)
                return 409, _error_payload(
                    TAKEOVER_REQUIRED_CODE,
                    "Input is blocked unless session is in human_takeover mode",
                    mode=state.mode,
                )
            cdp_sid = state.cdp_session_id
            vw = max(1, int(state.viewport_width))
            vh = max(1, int(state.viewport_height))

        action = str(body.get("action") or "").strip()
        try:
            if action in MOUSE_ACTIONS:
                return self._dispatch_mouse(session_id, cdp_sid, vw, vh, action, body)
            if action in KEY_ACTIONS:
                return self._dispatch_key(session_id, cdp_sid, action, body)
            if action in NAV_ACTIONS:
                return self._dispatch_nav(state, action)
        except CdpTimeoutError as exc:
            return 504, _error_payload("cdp.timeout", str(exc))
        except CdpCommandError as exc:
            return 502, _error_payload("cdp.command_failed", str(exc))
        return 400, _error_payload("request.invalid_payload", f"Unsupported input action: {action}")

    def _dispatch_mouse(
        self,
        session_id: str,
        cdp_sid: str | None,
        vw: int,
        vh: int,
        action: str,
        body: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        try:
            nx = _norm_coord(body.get("x"), "x")
            ny = _norm_coord(body.get("y"), "y")
        except ValueError as exc:
            return 400, _error_payload("request.invalid_payload", str(exc))
        px = round(nx * vw)
        py = round(ny * vh)
        button = str(body.get("button") or "left")
        if button not in ("left", "right", "middle", "none"):
            return 400, _error_payload("request.invalid_payload", "Invalid mouse button")
        modifiers = int(body.get("modifiers") or 0)

        if action in ("click", "dblclick"):
            click_count = 2 if action == "dblclick" else 1
            for ev_type in ("mousePressed", "mouseReleased"):
                self._cdp.call(
                    "Input.dispatchMouseEvent",
                    {
                        "type": ev_type,
                        "x": px,
                        "y": py,
                        "button": button,
                        "clickCount": click_count,
                        "modifiers": modifiers,
                    },
                    cdp_session_id=cdp_sid,
                )
        elif action == "move":
            self._cdp.call(
                "Input.dispatchMouseEvent",
                {"type": "mouseMoved", "x": px, "y": py, "button": "none", "modifiers": modifiers},
                cdp_session_id=cdp_sid,
            )
        elif action == "down":
            self._cdp.call(
                "Input.dispatchMouseEvent",
                {"type": "mousePressed", "x": px, "y": py, "button": button, "clickCount": 1, "modifiers": modifiers},
                cdp_session_id=cdp_sid,
            )
        elif action == "up":
            self._cdp.call(
                "Input.dispatchMouseEvent",
                {"type": "mouseReleased", "x": px, "y": py, "button": button, "clickCount": 1, "modifiers": modifiers},
                cdp_session_id=cdp_sid,
            )
        elif action == "wheel":
            dx = max(-2000.0, min(2000.0, float(body.get("delta_x") or 0.0)))
            dy = max(-2000.0, min(2000.0, float(body.get("delta_y") or 0.0)))
            self._cdp.call(
                "Input.dispatchMouseEvent",
                {"type": "mouseWheel", "x": px, "y": py, "deltaX": dx, "deltaY": dy, "modifiers": modifiers},
                cdp_session_id=cdp_sid,
            )
        _LOG.debug("input_mouse_dispatched session=%s action=%s", session_id, action)
        return 200, {"ok": True, "action": action}

    def _dispatch_key(
        self, session_id: str, cdp_sid: str | None, action: str, body: dict[str, Any]
    ) -> tuple[int, dict[str, Any]]:
        modifiers = int(body.get("modifiers") or 0)
        if action in ("text", "paste"):
            text = body.get("text")
            if not isinstance(text, str) or not text or len(text) > MAX_TEXT_LEN:
                return 400, _error_payload("request.invalid_payload", "Invalid text input payload")
            self._cdp.call("Input.insertText", {"text": text}, cdp_session_id=cdp_sid)
            _LOG.debug("input_text_dispatched session=%s action=%s", session_id, action)
            return 200, {"ok": True, "action": action}

        key = body.get("key")
        if not isinstance(key, str) or not key or len(key) > 64:
            return 400, _error_payload("request.invalid_payload", "Invalid key input payload")
        base_params: dict[str, Any] = {"key": key, "modifiers": modifiers}
        if isinstance(body.get("code"), str):
            base_params["code"] = body["code"][:64]
        steps = ("keyDown", "keyUp") if action == "key" else ("keyDown" if action == "keydown" else "keyUp")
        for ev_type in steps:
            self._cdp.call("Input.dispatchKeyEvent", {"type": ev_type, **base_params}, cdp_session_id=cdp_sid)
        _LOG.debug("input_key_dispatched session=%s action=%s", session_id, action)
        return 200, {"ok": True, "action": action}

    def _dispatch_nav(self, state: BrowserSessionState, action: str) -> tuple[int, dict[str, Any]]:
        cdp_sid = state.cdp_session_id
        if action == "nav_reload":
            self._cdp.call("Page.reload", {"ignoreCache": False}, cdp_session_id=cdp_sid)
        elif action == "nav_stop":
            self._cdp.call("Page.stopLoading", {}, cdp_session_id=cdp_sid)
        else:
            hist = self._cdp.call("Page.getNavigationHistory", {}, cdp_session_id=cdp_sid)
            entries = hist.get("entries") or []
            cur_idx = int(hist.get("currentIndex") or 0)
            target_idx = cur_idx - 1 if action == "nav_back" else cur_idx + 1
            if not (0 <= target_idx < len(entries)):
                return 409, _error_payload("browser.nav_unavailable", "Navigation history boundary reached")
            entry_id = entries[target_idx].get("id")
            self._cdp.call("Page.navigateToHistoryEntry", {"entryId": entry_id}, cdp_session_id=cdp_sid)
        return 200, {"ok": True, "action": action}

    def handle_control(self, session_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        action = str(body.get("action") or "").strip()
        if action not in ("takeover", "handback", "cancel_wait"):
            return 400, _error_payload("request.invalid_payload", f"Invalid control action: {action}")
        state = self._registry.get(session_id)
        if state is None:
            return 404, _error_payload("resource.not_found", "Unknown browser session")

        note: str | None = None
        if action == "handback" and isinstance(body.get("note"), str):
            raw_note = body["note"].strip()
            note = raw_note[:512] if raw_note else None

        with self._lock:
            now_s = int(time.time())
            if action == "takeover":
                state.mode = "human_takeover"
                state.wait_reason = None
                state.updated_at = now_s
            elif action == "handback":
                state.mode = "agent_active"
                state.handback_note = note
                state.wait_reason = None
                state.updated_at = now_s
            elif action == "cancel_wait":
                state.mode = "agent_active"
                state.wait_reason = "cancelled_by_user"
                state.updated_at = now_s
            snapshot = state.to_state_event()

        self._emit_state(state)
        if action == "handback" and self._on_handback is not None:
            self._on_handback(state, note)
        if action == "cancel_wait" and self._on_cancel_wait is not None:
            self._on_cancel_wait(state)
        _LOG.info("session_control_applied session=%s action=%s mode=%s", session_id, action, state.mode)
        return 200, {"ok": True, "action": action, "state": snapshot}

    def handle_context_menu(self, session_id: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        state = self._registry.get(session_id)
        if state is None:
            return 404, _error_payload("resource.not_found", "Unknown browser session")
        try:
            nx = _norm_coord(body.get("x"), "x")
            ny = _norm_coord(body.get("y"), "y")
        except ValueError as exc:
            return 400, _error_payload("request.invalid_payload", str(exc))

        px = round(nx * max(1, int(state.viewport_width)))
        py = round(ny * max(1, int(state.viewport_height)))
        try:
            eval_res = self._cdp.call(
                "Runtime.evaluate",
                {
                    "expression": f"({_HIT_TEST_JS})({json.dumps(px)}, {json.dumps(py)})",
                    "returnByValue": True,
                },
                cdp_session_id=state.cdp_session_id,
            )
        except CdpTimeoutError as exc:
            return 504, _error_payload("cdp.timeout", str(exc))
        except CdpCommandError as exc:
            return 502, _error_payload("cdp.command_failed", str(exc))
        raw_val = ((eval_res.get("result") or {}).get("value")) if isinstance(eval_res, dict) else None
        probe = raw_val if isinstance(raw_val, dict) else {}
        has_selection = bool(probe.get("has_selection"))
        can_paste = bool(probe.get("can_paste"))
        link_url = sanitize_http_link(probe.get("link_url"))

        items = [
            {"id": "copy", "enabled": has_selection},
            {"id": "paste", "enabled": can_paste},
            {"id": "copy_link_address", "enabled": link_url is not None, "url": link_url},
            {"id": "open_external_link", "enabled": link_url is not None, "url": link_url},
        ]
        return 200, {
            "session_id": session_id,
            "has_selection": has_selection,
            "can_paste": can_paste,
            "link_url": link_url,
            "items": items,
        }
