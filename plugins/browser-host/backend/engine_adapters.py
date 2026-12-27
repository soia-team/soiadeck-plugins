"""Adapters binding real BrowserEngine (--remote-debugging-pipe) to P1-3 MCP and P1-4 HTTP/SSE."""

from __future__ import annotations

import base64
import json
import re
import threading
from typing import Any, Callable

from .browser_engine import BrowserEngine, _TabState
from .browser_host_p1_4.cdp_channel import CdpCommandError, CdpTimeoutError, CdpTransportPort
from .errors import BrowserEngineError
from .mcp_errors import BrowserToolError
from .takeover_state import sanitize_debug_text, sanitize_debug_value, sanitize_network_entry

_REF_RE = re.compile(r"e[0-9]{1,6}")

_MODIFIER_BITS = {"alt": 1, "ctrl": 2, "meta": 4, "shift": 8}

_KEY_VK_CODES: dict[str, tuple[str, int, str]] = {
    "Enter": ("Enter", 13, "\r"),
    "Escape": ("Escape", 27, ""),
    "Tab": ("Tab", 9, ""),
    "Backspace": ("Backspace", 8, ""),
    "Delete": ("Delete", 46, ""),
    "Space": ("Space", 32, " "),
    "ArrowUp": ("ArrowUp", 38, ""),
    "ArrowDown": ("ArrowDown", 40, ""),
    "ArrowLeft": ("ArrowLeft", 37, ""),
    "ArrowRight": ("ArrowRight", 39, ""),
    "Home": ("Home", 36, ""),
    "End": ("End", 35, ""),
    "PageUp": ("PageUp", 33, ""),
    "PageDown": ("PageDown", 34, ""),
    **{f"F{i}": (f"F{i}", 111 + i, "") for i in range(1, 13)},
}

_SNAPSHOT_DOM_JS = """(() => {
  const out = [];
  const selectors = 'a[href],button,input,textarea,select,[role="button"],[role="link"],[role="textbox"]';
  const nodes = Array.from(document.querySelectorAll(selectors)).slice(0, 60);
  let idx = 1;
  for (const el of nodes) {
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) continue;
    const tag = (el.tagName || '').toLowerCase();
    const roleAttr = el.getAttribute('role') || '';
    const inputType = tag === 'input' ? String(el.getAttribute('type') || 'text').toLowerCase() : '';
    let role = roleAttr;
    if (!role) {
      if (tag === 'a') role = 'link';
      else if (tag === 'button') role = 'button';
      else if (tag === 'textarea' || (tag === 'input' && !/^(button|submit|reset|checkbox|radio)$/i.test(inputType))) role = 'textbox';
      else role = tag;
    }
    const label = (
      el.getAttribute('aria-label') ||
      el.getAttribute('placeholder') ||
      (el.innerText || el.textContent || '')
    ).trim().slice(0, 120);
    const ref = 'e' + idx++;
    el.setAttribute('data-soia-ref', ref);
    out.push({
      ref,
      role,
      tag,
      type: inputType,
      name: label,
      value: inputType === 'password' ? '' : (typeof el.value === 'string' ? el.value.slice(0, 120) : ''),
      x: rect.left + rect.width / 2,
      y: rect.top + rect.height / 2,
      href: tag === 'a' ? String(el.getAttribute('href') || '').slice(0, 240) : ''
    });
  }
  return {
    url: String(window.location.href || 'about:blank'),
    title: String(document.title || ''),
    elements: out
  };
})()"""


def _validate_viewport(width: int, height: int) -> tuple[int, int]:
    return max(320, min(3840, int(width))), max(240, min(2160, int(height)))


class BrowserEngineCdpTransport(CdpTransportPort):
    """CdpTransportPort implementation forwarding to a real BrowserEngine pipe process."""

    def __init__(self, engine: BrowserEngine) -> None:
        self._engine = engine
        self._lock = threading.Lock()
        self._unsubs: list[Callable[[], None]] = []

    def _map_error(self, method: str, exc: BrowserEngineError) -> Exception:
        if exc.code == "timeout":
            return CdpTimeoutError(exc.message)
        raw_code = exc.details.get("cdp_code") if isinstance(exc.details, dict) else None
        cdp_code = raw_code if isinstance(raw_code, int) else -1
        return CdpCommandError(method, cdp_code, exc.message)

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        cdp_session_id: str | None = None,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        try:
            return self._engine.call_cdp(
                method,
                params,
                cdp_session_id=cdp_session_id,
                timeout=timeout_s,
            )
        except BrowserEngineError as exc:
            raise self._map_error(method, exc) from exc

    def subscribe_event(
        self, method: str, callback: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        def _dispatch(ev_method: str, params: dict[str, Any], cdp_sid: str | None) -> None:
            if ev_method != method:
                return
            callback({"method": ev_method, "params": params, "sessionId": cdp_sid})

        unsub = self._engine.add_cdp_event_listener(_dispatch)
        with self._lock:
            self._unsubs.append(unsub)
        return unsub

    def close(self) -> None:
        with self._lock:
            unsubs = list(self._unsubs)
            self._unsubs.clear()
        for unsub in unsubs:
            try:
                unsub()
            except Exception:  # noqa: BLE001
                pass

    def _apply_viewport(self, cdp_sid: str, width: int, height: int) -> None:
        vw, vh = _validate_viewport(width, height)
        try:
            self._engine.call_cdp(
                "Emulation.setDeviceMetricsOverride",
                {"width": vw, "height": vh, "deviceScaleFactor": 1, "mobile": False},
                cdp_session_id=cdp_sid,
                timeout=3.0,
            )
        except BrowserEngineError:
            pass

    def ensure_session_tab(
        self,
        session_id: str,
        *,
        width: int = 1280,
        height: int = 800,
    ) -> _TabState:
        had_tab = self._engine.active_tab_for_session(session_id)
        tab = self._engine.ensure_session_tab(session_id, owner_mode="agent")
        if had_tab is None:
            self._apply_viewport(tab.cdp_session_id, width, height)
        return tab

    def _history_summary(self, tab: _TabState) -> tuple[str, str, bool, bool]:
        can_back = False
        can_forward = False
        url = tab.current_url or "about:blank"
        title = ""
        try:
            hist = self._engine.call_cdp(
                "Page.getNavigationHistory",
                {},
                cdp_session_id=tab.cdp_session_id,
                timeout=3.0,
            )
            entries = hist.get("entries") or []
            cur_idx = int(hist.get("currentIndex") or 0)
            if isinstance(entries, list) and 0 <= cur_idx < len(entries):
                entry = entries[cur_idx]
                if isinstance(entry, dict):
                    url = str(entry.get("url") or url)
                    title = str(entry.get("title") or "")
                can_back = cur_idx > 0
                can_forward = cur_idx + 1 < len(entries)
        except BrowserEngineError:
            pass
        if not title:
            try:
                eval_res = self._engine.call_cdp(
                    "Runtime.evaluate",
                    {"expression": "String(document.title || '')", "returnByValue": True},
                    cdp_session_id=tab.cdp_session_id,
                    timeout=3.0,
                )
                val = ((eval_res.get("result") or {}).get("value")) if isinstance(eval_res, dict) else ""
                if isinstance(val, str):
                    title = val
            except BrowserEngineError:
                pass
        return url, title, can_back, can_forward

    def navigate_session(
        self,
        session_id: str,
        *,
        action: str = "goto",
        url: str | None = None,
        width: int = 1280,
        height: int = 800,
    ) -> dict[str, Any]:
        """Navigate or step history on the session's active Chromium tab under SSRF checks."""
        if action == "goto":
            target = (url or "").strip()
            if not target:
                raise BrowserEngineError("invalid_url", "URL is required for goto navigation.")
            self._engine.validate_navigation_url(target, session_id=session_id)
            tab = self.ensure_session_tab(session_id, width=width, height=height)
            self._engine.navigate(tab.tab_id, target)
            tab.current_url = target
            tab.top_level_url = target
        else:
            tab = self.ensure_session_tab(session_id, width=width, height=height)
            if action == "reload":
                self._engine.call_cdp("Page.reload", {"ignoreCache": False}, cdp_session_id=tab.cdp_session_id)
            elif action == "stop":
                self._engine.call_cdp("Page.stopLoading", {}, cdp_session_id=tab.cdp_session_id)
            elif action in ("back", "forward"):
                hist = self._engine.call_cdp("Page.getNavigationHistory", {}, cdp_session_id=tab.cdp_session_id)
                entries = hist.get("entries") or []
                cur_idx = int(hist.get("currentIndex") or 0)
                target_idx = cur_idx - 1 if action == "back" else cur_idx + 1
                if not isinstance(entries, list) or not (0 <= target_idx < len(entries)):
                    raise BrowserEngineError("browser.nav_unavailable", "Navigation history boundary reached.")
                entry_id = entries[target_idx].get("id")
                self._engine.call_cdp(
                    "Page.navigateToHistoryEntry",
                    {"entryId": entry_id},
                    cdp_session_id=tab.cdp_session_id,
                )
            else:
                raise BrowserEngineError("invalid_request", f"Unsupported navigate action: {action}")

        cur_url, title, can_back, can_forward = self._history_summary(tab)
        tab.current_url = cur_url
        return {
            "page_id": tab.tab_id,
            "cdp_session_id": tab.cdp_session_id,
            "url": cur_url,
            "title": title,
            "can_go_back": can_back,
            "can_go_forward": can_forward,
        }


class EngineBrowserPageAdapter:
    """BrowserPageEngine adapter delegating P1-3 MCP tool calls to live BrowserEngine."""

    def __init__(
        self,
        engine: BrowserEngine,
        *,
        transport: BrowserEngineCdpTransport | None = None,
        viewport_lookup: Callable[[str], tuple[int, int]] | None = None,
    ) -> None:
        self._engine = engine
        self._transport = transport or BrowserEngineCdpTransport(engine)
        self._viewport_lookup = viewport_lookup
        self._lock = threading.RLock()
        self._page_refs: dict[str, dict[str, dict[str, Any]]] = {}

    def _map_tool_error(self, exc: BrowserEngineError) -> BrowserToolError:
        code = exc.code if exc.code in {
            "invalid_argument",
            "page_not_found",
            "page_limit",
            "url_blocked",
            "navigation_failed",
            "cert_error",
            "element_not_found",
            "timeout",
            "user_takeover",
            "browser_disabled",
            "unauthorized",
            "internal_error",
        } else "navigation_failed" if exc.code.startswith("browser.") else "internal_error"
        return BrowserToolError(code, exc.message, retryable=exc.retryable, details=exc.details)

    def _tab_for_session_page(self, session_id: str, page_id: str) -> _TabState:
        tabs = self._engine.session_tabs(session_id)
        for tab in tabs:
            if tab.tab_id == page_id:
                return tab
        raise BrowserToolError("page_not_found", f"Page '{page_id}' was not found for session.", details={"page_id": page_id})

    def _eval_page(self, tab: _TabState, expr: str) -> Any:
        res = self._engine.call_cdp(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True},
            cdp_session_id=tab.cdp_session_id,
            timeout=10.0,
        )
        return ((res.get("result") or {}).get("value")) if isinstance(res, dict) else None

    def open_page(self, session_id: str, *, url: str = "about:blank") -> dict[str, Any]:
        try:
            tab = self._engine.open_tab(session_id, url=url, owner_mode="agent")
            vw, vh = self._viewport_lookup(session_id) if self._viewport_lookup is not None else (1280, 800)
            self._transport._apply_viewport(tab.cdp_session_id, vw, vh)
            cur_url, title, _, _ = self._transport._history_summary(tab)
            return {"page_id": tab.tab_id, "url": cur_url, "title": title}
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc

    def navigate_page(
        self,
        session_id: str,
        page_id: str,
        *,
        url: str | None = None,
        action: str = "goto",
    ) -> dict[str, Any]:
        tab = self._tab_for_session_page(session_id, page_id)
        try:
            if action == "goto":
                target = (url or "").strip()
                if not target:
                    raise BrowserToolError("invalid_argument", "Argument 'url' is required when action is 'goto'.")
                self._engine.navigate(tab.tab_id, target)
            elif action == "reload":
                self._engine.call_cdp("Page.reload", {"ignoreCache": False}, cdp_session_id=tab.cdp_session_id)
            elif action in ("back", "forward"):
                hist = self._engine.call_cdp("Page.getNavigationHistory", {}, cdp_session_id=tab.cdp_session_id)
                entries = hist.get("entries") or []
                cur_idx = int(hist.get("currentIndex") or 0)
                target_idx = cur_idx - 1 if action == "back" else cur_idx + 1
                if isinstance(entries, list) and 0 <= target_idx < len(entries):
                    self._engine.call_cdp(
                        "Page.navigateToHistoryEntry",
                        {"entryId": entries[target_idx].get("id")},
                        cdp_session_id=tab.cdp_session_id,
                    )
            else:
                raise BrowserToolError("invalid_argument", f"Unsupported navigate action: {action}")
            cur_url, title, _, _ = self._transport._history_summary(tab)
            return {"page_id": tab.tab_id, "url": cur_url, "title": title}
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc

    def screenshot_png(self, session_id: str, page_id: str, *, full_page: bool = False) -> bytes:
        tab = self._tab_for_session_page(session_id, page_id)
        try:
            params: dict[str, Any] = {"format": "png"}
            if full_page:
                params["captureBeyondViewport"] = True
            res = self._engine.call_cdp("Page.captureScreenshot", params, cdp_session_id=tab.cdp_session_id, timeout=15.0)
            data_b64 = res.get("data") if isinstance(res, dict) else None
            if not isinstance(data_b64, str) or not data_b64:
                raise BrowserToolError("internal_error", "Empty screenshot buffer from CDP.")
            return base64.b64decode(data_b64)
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc

    def snapshot_a11y(self, session_id: str, page_id: str) -> dict[str, Any]:
        tab = self._tab_for_session_page(session_id, page_id)
        try:
            raw = self._eval_page(tab, _SNAPSHOT_DOM_JS)
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc
        snap = raw if isinstance(raw, dict) else {}
        elements = [item for item in (snap.get("elements") or ()) if isinstance(item, dict)]
        with self._lock:
            self._page_refs[tab.tab_id] = {str(item["ref"]): item for item in elements if item.get("ref")}
        return {
            "page_id": tab.tab_id,
            "url": str(snap.get("url") or tab.current_url or "about:blank"),
            "title": str(snap.get("title") or ""),
            "elements": elements,
        }

    def list_pages(self, session_id: str) -> list[dict[str, Any]]:
        tabs = self._engine.session_tabs(session_id)
        active = self._engine.active_tab_for_session(session_id)
        active_tab = active.tab_id if active is not None else (tabs[-1].tab_id if tabs else None)
        out: list[dict[str, Any]] = []
        for tab in tabs:
            cur_url, title, _, _ = self._transport._history_summary(tab)
            out.append(
                {
                    "page_id": tab.tab_id,
                    "url": cur_url,
                    "title": title,
                    "active": tab.tab_id == active_tab,
                }
            )
        return out

    def select_page(self, session_id: str, page_id: str) -> dict[str, Any]:
        try:
            tab = self._engine.select_tab(session_id, page_id)
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc
        cur_url, title, _, _ = self._transport._history_summary(tab)
        return {"page_id": tab.tab_id, "url": cur_url, "title": title, "active": True}

    def console_messages(
        self,
        session_id: str,
        page_id: str,
        *,
        level: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        try:
            return self._engine.get_console_messages(session_id, page_id, level=level, limit=limit)
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc

    def network_requests(
        self,
        session_id: str,
        page_id: str,
        *,
        limit: int = 50,
        resource_type: str | None = None,
    ) -> list[dict[str, Any]]:
        try:
            rows = self._engine.get_network_requests(session_id, page_id, limit=limit, resource_type=resource_type)
            return [sanitize_network_entry(row) for row in rows]
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc

    def press_key(
        self,
        session_id: str,
        page_id: str,
        *,
        key: str,
        modifiers: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        tab = self._tab_for_session_page(session_id, page_id)
        mod_mask = 0
        for mod in modifiers:
            mod_mask |= _MODIFIER_BITS.get(mod, 0)
        if key in _KEY_VK_CODES:
            code, vk, text = _KEY_VK_CODES[key]
            cdp_key = " " if key == "Space" else key
        else:
            code = f"Key{key.upper()}" if key.isalpha() and key.isascii() else (f"Digit{key}" if key.isdigit() and key.isascii() else "")
            vk = ord(key.upper()) if len(key) == 1 and key.isascii() else 0
            text = key if (len(key) == 1 and not (mod_mask & (_MODIFIER_BITS["ctrl"] | _MODIFIER_BITS["meta"]))) else ""
            cdp_key = key
        try:
            down_params: dict[str, Any] = {
                "type": "keyDown",
                "key": cdp_key,
                "modifiers": mod_mask,
            }
            up_params: dict[str, Any] = {
                "type": "keyUp",
                "key": cdp_key,
                "modifiers": mod_mask,
            }
            if code:
                down_params["code"] = code
                up_params["code"] = code
            if vk:
                down_params["windowsVirtualKeyCode"] = vk
                up_params["windowsVirtualKeyCode"] = vk
            if text and not (mod_mask & (_MODIFIER_BITS["ctrl"] | _MODIFIER_BITS["meta"] | _MODIFIER_BITS["alt"])):
                down_params["text"] = text
            self._engine.call_cdp("Input.dispatchKeyEvent", down_params, cdp_session_id=tab.cdp_session_id)
            self._engine.call_cdp("Input.dispatchKeyEvent", up_params, cdp_session_id=tab.cdp_session_id)
            return {"pressed": True, "page_id": tab.tab_id, "key": key, "modifiers": list(modifiers)}
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc

    def evaluate_js(
        self,
        session_id: str,
        page_id: str,
        *,
        expression: str,
        timeout_seconds: float = 5.0,
    ) -> dict[str, Any]:
        tab = self._tab_for_session_page(session_id, page_id)
        try:
            res = self._engine.call_cdp(
                "Runtime.evaluate",
                {
                    "expression": expression,
                    "returnByValue": True,
                    "awaitPromise": True,
                    "userGesture": False,
                    "silent": True,
                },
                cdp_session_id=tab.cdp_session_id,
                timeout=max(0.1, min(float(timeout_seconds), 10.0)),
            )
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc
        if isinstance(res, dict) and isinstance(res.get("exceptionDetails"), dict):
            details = res["exceptionDetails"]
            exc_obj = details.get("exception") if isinstance(details.get("exception"), dict) else {}
            msg = sanitize_debug_text(str(exc_obj.get("description") or details.get("text") or "Evaluation failed."), limit=240)
            raise BrowserToolError("evaluate_failed", msg)
        remote = res.get("result") if isinstance(res, dict) and isinstance(res.get("result"), dict) else {}
        val_type = str(remote.get("type") or "undefined")
        raw_val = remote.get("value") if "value" in remote else None
        sanitized, truncated = sanitize_debug_value(raw_val)
        return {
            "page_id": tab.tab_id,
            "result": sanitized,
            "type": val_type,
            "truncated": truncated,
        }

    def close_page(self, session_id: str, page_id: str) -> dict[str, Any]:
        tab = self._tab_for_session_page(session_id, page_id)
        with self._lock:
            self._page_refs.pop(tab.tab_id, None)
        self._engine.close_tab(tab.tab_id)
        return {"closed": True, "page_id": page_id}

    def _resolve_ref_coords(self, tab: _TabState, ref: str) -> tuple[float, float]:
        if not isinstance(ref, str) or _REF_RE.fullmatch(ref) is None:
            raise BrowserToolError(
                "invalid_argument",
                "Argument 'ref' must match e<digits>.",
                details={"field": "ref"},
            )
        js = (
            f"(() => {{ const ref = {json.dumps(ref)};"
            "const el = document.querySelector('[data-soia-ref=\"' + ref + '\"]');"
            "if (!el) return null;"
            "el.scrollIntoView({block:'center', inline:'center'});"
            "const r = el.getBoundingClientRect();"
            "return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()"
        )
        pos = self._eval_page(tab, js)
        if not isinstance(pos, dict) or pos.get("x") is None or pos.get("y") is None:
            raise BrowserToolError("element_not_found", f"Element ref '{ref}' not found.", details={"ref": ref})
        return float(pos["x"]), float(pos["y"])

    def click_ref(
        self,
        session_id: str,
        page_id: str,
        *,
        ref: str,
        button: str = "left",
        click_count: int = 1,
    ) -> dict[str, Any]:
        tab = self._tab_for_session_page(session_id, page_id)
        btn = button if button in ("left", "right", "middle") else "left"
        cnt = max(1, min(3, int(click_count)))
        try:
            x, y = self._resolve_ref_coords(tab, ref)
            for ev_type in ("mousePressed", "mouseReleased"):
                self._engine.call_cdp(
                    "Input.dispatchMouseEvent",
                    {"type": ev_type, "x": x, "y": y, "button": btn, "clickCount": cnt},
                    cdp_session_id=tab.cdp_session_id,
                )
            cur_url, title, _, _ = self._transport._history_summary(tab)
            return {"page_id": tab.tab_id, "ref": ref, "url": cur_url, "title": title}
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc

    def type_ref(
        self,
        session_id: str,
        page_id: str,
        *,
        ref: str,
        text: str,
        submit: bool = False,
    ) -> dict[str, Any]:
        tab = self._tab_for_session_page(session_id, page_id)
        try:
            x, y = self._resolve_ref_coords(tab, ref)
            for ev_type in ("mousePressed", "mouseReleased"):
                self._engine.call_cdp(
                    "Input.dispatchMouseEvent",
                    {"type": ev_type, "x": x, "y": y, "button": "left", "clickCount": 1},
                    cdp_session_id=tab.cdp_session_id,
                )
            self._engine.call_cdp("Input.insertText", {"text": text}, cdp_session_id=tab.cdp_session_id)
            if submit:
                for ev_type in ("keyDown", "keyUp"):
                    self._engine.call_cdp(
                        "Input.dispatchKeyEvent",
                        {"type": ev_type, "key": "Enter", "code": "Enter"},
                        cdp_session_id=tab.cdp_session_id,
                    )
            return {"typed": True, "page_id": tab.tab_id, "ref": ref, "submit": bool(submit)}
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc

    def scroll_page(
        self,
        session_id: str,
        page_id: str,
        *,
        delta_x: int = 0,
        delta_y: int = 400,
        ref: str | None = None,
    ) -> dict[str, Any]:
        tab = self._tab_for_session_page(session_id, page_id)
        try:
            if ref is not None:
                self._resolve_ref_coords(tab, ref)
            res = self._eval_page(
                tab,
                f"(() => {{ window.scrollBy({int(delta_x)}, {int(delta_y)}); return {{scroll_x: Math.round(window.scrollX), scroll_y: Math.round(window.scrollY)}}; }})()",
            )
            out = res if isinstance(res, dict) else {"scroll_x": 0, "scroll_y": int(delta_y)}
            return {"page_id": tab.tab_id, **out}
        except BrowserEngineError as exc:
            raise self._map_tool_error(exc) from exc

    def get_page_summary(self, session_id: str, page_id: str | None = None) -> dict[str, Any]:
        tabs = self._engine.session_tabs(session_id)
        if not tabs:
            return {"page_id": page_id or "", "url": "about:blank", "title": "", "elements": []}
        tab = next((t for t in tabs if t.tab_id == page_id), tabs[-1]) if page_id else tabs[-1]
        try:
            snap = self.snapshot_a11y(session_id, tab.tab_id)
            return snap
        except BrowserToolError:
            cur_url, title, _, _ = self._transport._history_summary(tab)
            return {"page_id": tab.tab_id, "url": cur_url, "title": title, "elements": []}
