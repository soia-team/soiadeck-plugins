"""Minimal MCP tool definitions, PNG clamp helper, and dispatcher."""

from __future__ import annotations

import ast
import base64
from collections import deque
from dataclasses import dataclass, field
import json
import math
import re
import struct
import threading
import time
from typing import Any, Callable, Protocol
import zlib

from .mcp_errors import BrowserToolError
from .takeover_state import (
    ControlState,
    DEFAULT_TAKEOVER_WAIT_SECONDS,
    MAX_TAKEOVER_WAIT_SECONDS,
    TakeoverStateMachine,
    build_sanitized_handback_summary,
    detect_sensitive_reason,
    is_multiline_element,
    sanitize_debug_text,
    sanitize_debug_value,
    sanitize_element_for_agent,
    sanitize_network_entry,
    sanitize_url,
)

MAX_SCREENSHOT_EDGE_PX = 1600
MAX_WAIT_STEP_MS = 10000
MAX_PAGES_PER_SESSION = 3
MAX_DEBUG_BUFFER_SIZE = 200
MAX_EVAL_EXPRESSION_LEN = 4096
MAX_EVAL_RESULT_BYTES = 16384
MAX_EVAL_TIMEOUT_SECONDS = 10.0
MIN_EVAL_TIMEOUT_SECONDS = 0.1
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

ALLOWED_CONSOLE_LEVELS = frozenset({"all", "log", "info", "warning", "error", "debug"})
ALLOWED_MODIFIERS = frozenset({"ctrl", "alt", "shift", "meta"})
ALLOWED_NAMED_KEYS = frozenset(
    {
        "Enter",
        "Escape",
        "Tab",
        "Backspace",
        "Delete",
        "Space",
        "ArrowUp",
        "ArrowDown",
        "ArrowLeft",
        "ArrowRight",
        "Home",
        "End",
        "PageUp",
        "PageDown",
        *(f"F{i}" for i in range(1, 13)),
    }
)

_BLOCKED_EVAL_PATTERNS = (
    re.compile(r"\bdocument\s*\.\s*cookie\b"),
    re.compile(r"\blocalStorage\b"),
    re.compile(r"\bsessionStorage\b"),
    re.compile(r"\bindexedDB\b"),
    re.compile(r"\bcaches\s*\."),
    re.compile(r"\bfetch\s*\("),
    re.compile(r"\bXMLHttpRequest\b"),
    re.compile(r"\bWebSocket\b"),
    re.compile(r"\bEventSource\b"),
    re.compile(r"\bsendBeacon\b"),
    re.compile(r"\bnavigator\s*\.\s*(?:clipboard|credentials)\b"),
    re.compile(r"\bwindow\s*\.\s*open\b"),
    re.compile(r"\beval\s*\("),
    re.compile(r"\bnew\s+Function\b"),
    re.compile(r"\bimport\s*\("),
    re.compile(r"""\[\s*['"`](?:cookie|localStorage|sessionStorage|indexedDB)['"`]\s*\]"""),
)


def validate_press_key_args(key: Any, modifiers: Any) -> tuple[str, tuple[str, ...]]:
    """Validate named or single printable key and modifier allowlist."""
    if not isinstance(key, str) or not key or any(c in key for c in ("\r", "\n", "\x00")):
        raise BrowserToolError("invalid_argument", "Argument 'key' must be a non-empty valid key name or printable character.", details={"field": "key"})
    if key not in ALLOWED_NAMED_KEYS and not (len(key) == 1 and key.isprintable()):
        raise BrowserToolError("invalid_argument", f"Unsupported key: {key}", details={"field": "key"})
    if modifiers is None:
        return key, ()
    if not isinstance(modifiers, (list, tuple)):
        raise BrowserToolError("invalid_argument", "Argument 'modifiers' must be a list of strings.", details={"field": "modifiers"})
    norm: list[str] = []
    for raw in modifiers:
        if not isinstance(raw, str):
            raise BrowserToolError("invalid_argument", "Each modifier must be a string.", details={"field": "modifiers"})
        m = raw.strip().lower()
        if m not in ALLOWED_MODIFIERS:
            raise BrowserToolError("invalid_argument", f"Unsupported modifier: {raw}", details={"field": "modifiers"})
        if m not in norm:
            norm.append(m)
    return key, tuple(norm)


def validate_evaluate_expression(expression: Any) -> str:
    """Reject empty, oversized, or credential-accessing/network-capable JS expressions."""
    if not isinstance(expression, str) or not expression.strip():
        raise BrowserToolError("invalid_argument", "Argument 'expression' must be a non-empty string.", details={"field": "expression"})
    cleaned = expression.strip()
    if len(cleaned) > MAX_EVAL_EXPRESSION_LEN:
        raise BrowserToolError(
            "invalid_argument",
            f"Expression exceeds maximum length ({MAX_EVAL_EXPRESSION_LEN}).",
            details={"field": "expression"},
        )
    for pattern in _BLOCKED_EVAL_PATTERNS:
        if pattern.search(cleaned):
            raise BrowserToolError(
                "evaluate_blocked",
                "Expression accesses a restricted API or credential store.",
                details={"reason": "blocked_api"},
            )
    return cleaned


class NotificationCoordinator(Protocol):
    """Subset of notification coordinator required by MCP tool dispatch."""

    def emit_takeover_required(self, session_id: str, *, reason: str) -> bool: ...

    def resolve_takeover_required(self, session_id: str, *, resolution: str = "handed_back") -> bool: ...


class BrowserPageEngine(Protocol):
    """Engine interface decoupled so pipe-CDP core and test stubs plug in cleanly."""

    def open_page(self, session_id: str, *, url: str = "about:blank") -> dict[str, Any]: ...

    def navigate_page(
        self,
        session_id: str,
        page_id: str,
        *,
        url: str | None = None,
        action: str = "goto",
    ) -> dict[str, Any]: ...

    def screenshot_png(self, session_id: str, page_id: str, *, full_page: bool = False) -> bytes: ...

    def snapshot_a11y(self, session_id: str, page_id: str) -> dict[str, Any]: ...

    def list_pages(self, session_id: str) -> list[dict[str, Any]]: ...

    def close_page(self, session_id: str, page_id: str) -> dict[str, Any]: ...

    def click_ref(
        self,
        session_id: str,
        page_id: str,
        *,
        ref: str,
        button: str = "left",
        click_count: int = 1,
    ) -> dict[str, Any]: ...

    def type_ref(
        self,
        session_id: str,
        page_id: str,
        *,
        ref: str,
        text: str,
        submit: bool = False,
    ) -> dict[str, Any]: ...

    def scroll_page(
        self,
        session_id: str,
        page_id: str,
        *,
        delta_x: int = 0,
        delta_y: int = 400,
        ref: str | None = None,
    ) -> dict[str, Any]: ...

    def get_page_summary(self, session_id: str, page_id: str | None = None) -> dict[str, Any]: ...

    def console_messages(
        self,
        session_id: str,
        page_id: str,
        *,
        level: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]: ...

    def network_requests(
        self,
        session_id: str,
        page_id: str,
        *,
        limit: int = 50,
        resource_type: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def select_page(self, session_id: str, page_id: str) -> dict[str, Any]: ...

    def press_key(
        self,
        session_id: str,
        page_id: str,
        *,
        key: str,
        modifiers: tuple[str, ...] = (),
    ) -> dict[str, Any]: ...

    def evaluate_js(
        self,
        session_id: str,
        page_id: str,
        *,
        expression: str,
        timeout_seconds: float = 5.0,
    ) -> dict[str, Any]: ...


def encode_solid_png(width: int, height: int, *, rgba: tuple[int, int, int, int] = (24, 32, 48, 255)) -> bytes:
    """Build a valid in-memory RGBA PNG without external imaging libraries."""
    if width < 1 or height < 1:
        raise ValueError("PNG dimensions must be positive")
    row = b"\x00" + (bytes(rgba) * width)
    raw = row * height
    compressed = zlib.compress(raw, level=6)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", compressed) + _chunk(b"IEND", b"")


def read_png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    """Read (width, height) from a PNG byte buffer IHDR chunk."""
    if len(png_bytes) < 24 or png_bytes[:8] != PNG_SIGNATURE:
        raise BrowserToolError("internal_error", "Screenshot buffer is not a valid PNG image.")
    length, tag = struct.unpack(">I4s", png_bytes[8:16])
    if tag != b"IHDR" or length != 13:
        raise BrowserToolError("internal_error", "Screenshot PNG missing valid IHDR header.")
    width, height = struct.unpack(">II", png_bytes[16:24])
    if width < 1 or height < 1:
        raise BrowserToolError("internal_error", "Screenshot PNG has zero dimensions.")
    return width, height


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def clamp_png_max_edge(png_bytes: bytes, *, max_edge: int = MAX_SCREENSHOT_EDGE_PX) -> tuple[bytes, int, int]:
    """Clamp screenshot PNG so max(width, height) <= max_edge entirely in memory."""
    width, height = read_png_dimensions(png_bytes)
    if max(width, height) <= max_edge:
        return png_bytes, width, height

    bit_depth, color_type, comp_method, filter_method, interlace = struct.unpack(">BBBBB", png_bytes[24:29])
    channels_by_type = {0: 1, 2: 3, 4: 2, 6: 4}
    if (
        bit_depth != 8
        or comp_method != 0
        or filter_method != 0
        or interlace != 0
        or color_type not in channels_by_type
    ):
        raise BrowserToolError(
            "internal_error",
            "Screenshot exceeded maximum edge and could not be resized cleanly.",
            details={"width": width, "height": height, "max_edge": max_edge},
        )

    pos = 8
    idat_parts: list[bytes] = []
    while pos + 8 <= len(png_bytes):
        chunk_len, chunk_type = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        data_start = pos + 8
        data_end = data_start + chunk_len
        if data_end + 4 > len(png_bytes):
            break
        if chunk_type == b"IDAT":
            idat_parts.append(png_bytes[data_start:data_end])
        elif chunk_type == b"IEND":
            break
        pos = data_end + 4

    channels = channels_by_type[color_type]
    stride = width * channels
    raw = zlib.decompress(b"".join(idat_parts))
    if len(raw) < height * (stride + 1):
        raise BrowserToolError("internal_error", "Corrupted PNG scanline buffer.")

    rows: list[bytes] = []
    prev = bytearray(stride)
    offset = 0
    for _ in range(height):
        flt = raw[offset]
        offset += 1
        scan = bytearray(raw[offset : offset + stride])
        offset += stride
        if flt == 1:
            for i in range(channels, stride):
                scan[i] = (scan[i] + scan[i - channels]) & 0xFF
        elif flt == 2:
            for i in range(stride):
                scan[i] = (scan[i] + prev[i]) & 0xFF
        elif flt == 3:
            for i in range(stride):
                left = scan[i - channels] if i >= channels else 0
                scan[i] = (scan[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif flt == 4:
            for i in range(stride):
                left = scan[i - channels] if i >= channels else 0
                up = prev[i]
                up_left = prev[i - channels] if i >= channels else 0
                scan[i] = (scan[i] + _paeth_predictor(left, up, up_left)) & 0xFF
        elif flt != 0:
            raise BrowserToolError("internal_error", "Unsupported PNG filter type during clamping.")
        rows.append(bytes(scan))
        prev = scan

    scale = max(width, height) / float(max_edge)
    new_w = max(1, min(max_edge, int(round(width / scale))))
    new_h = max(1, min(max_edge, int(round(height / scale))))
    out_raw = bytearray()
    for ny in range(new_h):
        sy = min(height - 1, int(ny * height / new_h))
        src_row = rows[sy]
        out_raw.append(0)
        for nx in range(new_w):
            sx = min(width - 1, int(nx * width / new_w)) * channels
            out_raw.extend(src_row[sx : sx + channels])

    compressed = zlib.compress(bytes(out_raw), level=6)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", new_w, new_h, 8, color_type, 0, 0, 0)
    clamped = PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", compressed) + _chunk(b"IEND", b"")
    return clamped, new_w, new_h


@dataclass
class _StubPageRecord:
    page_id: str
    session_id: str
    history: list[dict[str, Any]] = field(default_factory=list)
    history_idx: int = 0
    scroll_y: int = 0
    screenshot_size: tuple[int, int] = (1280, 720)
    console_messages: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=MAX_DEBUG_BUFFER_SIZE))
    network_requests: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=MAX_DEBUG_BUFFER_SIZE))
    pressed_keys: list[dict[str, Any]] = field(default_factory=list)


class InMemoryStubPageEngine:
    """Deterministic in-memory browser page backend for standalone tests and E2E stubs."""

    def __init__(
        self,
        *,
        url_validator: Callable[[str], None] | None = None,
        route_catalog: dict[str, dict[str, Any]] | None = None,
        eval_handler: Callable[[str, str, str, float], Any] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._url_validator = url_validator
        self._route_catalog = dict(route_catalog or {})
        self._eval_handler = eval_handler
        self._pages: dict[str, _StubPageRecord] = {}
        self._session_pages: dict[str, list[str]] = {}
        self._active_page: dict[str, str] = {}
        self._next_id = 1

    def record_console_message(
        self,
        session_id: str,
        page_id: str,
        *,
        level: str = "log",
        text: str,
        source: str = "console",
    ) -> None:
        """Append a synthetic console message to the page's bounded ring buffer."""
        norm_level = level.strip().lower()
        if norm_level == "warn":
            norm_level = "warning"
        with self._lock:
            rec = self._get_page(session_id, page_id)
            rec.console_messages.append(
                {
                    "level": norm_level,
                    "text": text,
                    "timestamp": time.time(),
                    "source": source,
                }
            )

    def record_network_request(self, session_id: str, page_id: str, entry: dict[str, Any]) -> None:
        """Append a synthetic network request entry to the page's bounded ring buffer."""
        with self._lock:
            rec = self._get_page(session_id, page_id)
            rec.network_requests.append(dict(entry))

    def register_route(self, url: str, page_spec: dict[str, Any]) -> None:
        """Configure synthetic DOM/elements/screenshot dimensions returned for a URL."""
        with self._lock:
            self._route_catalog[url] = dict(page_spec)

    def _default_spec(self, url: str) -> dict[str, Any]:
        if url in self._route_catalog:
            spec = dict(self._route_catalog[url])
            return {
                "url": url,
                "title": str(spec.get("title", "Example Page")),
                "elements": [dict(e) for e in spec.get("elements", ())],
                "screenshot_size": tuple(spec.get("screenshot_size", (1280, 720))),
            }
        return {
            "url": url,
            "title": "Blank Page" if url == "about:blank" else "Loaded Page",
            "elements": [],
            "screenshot_size": (1280, 720),
        }

    def _get_page(self, session_id: str, page_id: str) -> _StubPageRecord:
        page = self._pages.get(page_id)
        if page is None or page.session_id != session_id:
            raise BrowserToolError("page_not_found", f"Unknown page_id: {page_id}", details={"page_id": page_id})
        return page

    def _validate_url(self, url: str) -> None:
        if self._url_validator is not None:
            self._url_validator(url)
            return
        lower = url.lower().strip()
        if lower.startswith(("file:", "chrome:", "javascript:", "vbscript:")):
            raise BrowserToolError("url_blocked", "Blocked restricted URL scheme.", details={"scheme": lower.split(":", 1)[0]})

    def open_page(self, session_id: str, *, url: str = "about:blank") -> dict[str, Any]:
        self._validate_url(url)
        with self._lock:
            ids = self._session_pages.setdefault(session_id, [])
            if len(ids) >= MAX_PAGES_PER_SESSION:
                raise BrowserToolError("page_limit", "Maximum pages per session reached.", details={"limit": MAX_PAGES_PER_SESSION})
            page_id = f"p{self._next_id}"
            self._next_id += 1
            spec = self._default_spec(url)
            rec = _StubPageRecord(
                page_id=page_id,
                session_id=session_id,
                history=[spec],
                history_idx=0,
                screenshot_size=spec["screenshot_size"],
            )
            self._pages[page_id] = rec
            ids.append(page_id)
            self._active_page[session_id] = page_id
            return {"page_id": page_id, "url": spec["url"], "title": spec["title"]}

    def navigate_page(
        self,
        session_id: str,
        page_id: str,
        *,
        url: str | None = None,
        action: str = "goto",
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._get_page(session_id, page_id)
            if action == "back":
                if rec.history_idx > 0:
                    rec.history_idx -= 1
            elif action == "forward":
                if rec.history_idx + 1 < len(rec.history):
                    rec.history_idx += 1
            elif action == "reload":
                pass
            elif action == "goto":
                if not url:
                    raise BrowserToolError("invalid_argument", "url is required when action='goto'.")
                self._validate_url(url)
                spec = self._default_spec(url)
                del rec.history[rec.history_idx + 1 :]
                rec.history.append(spec)
                rec.history_idx = len(rec.history) - 1
                rec.screenshot_size = spec["screenshot_size"]
            else:
                raise BrowserToolError("invalid_argument", f"Unsupported navigation action: {action}")
            cur = rec.history[rec.history_idx]
            return {"page_id": page_id, "url": cur["url"], "title": cur["title"]}

    def screenshot_png(self, session_id: str, page_id: str, *, full_page: bool = False) -> bytes:
        with self._lock:
            rec = self._get_page(session_id, page_id)
            w, h = rec.screenshot_size
            if full_page:
                h = max(h, 900)
            return encode_solid_png(w, h)

    def snapshot_a11y(self, session_id: str, page_id: str) -> dict[str, Any]:
        with self._lock:
            rec = self._get_page(session_id, page_id)
            cur = rec.history[rec.history_idx]
            return {
                "page_id": page_id,
                "url": cur["url"],
                "title": cur["title"],
                "elements": [dict(e) for e in cur["elements"]],
            }

    def list_pages(self, session_id: str) -> list[dict[str, Any]]:
        with self._lock:
            ids = list(self._session_pages.get(session_id, ()))
            active_id = self._active_page.get(session_id)
            if active_id not in ids:
                active_id = ids[-1] if ids else None
            out: list[dict[str, Any]] = []
            for pid in ids:
                rec = self._pages[pid]
                cur = rec.history[rec.history_idx]
                out.append(
                    {
                        "page_id": pid,
                        "url": cur["url"],
                        "title": cur["title"],
                        "active": pid == active_id,
                    }
                )
            return out

    def close_page(self, session_id: str, page_id: str) -> dict[str, Any]:
        with self._lock:
            self._get_page(session_id, page_id)
            self._pages.pop(page_id, None)
            ids = self._session_pages.get(session_id, [])
            if page_id in ids:
                ids.remove(page_id)
            if self._active_page.get(session_id) == page_id:
                if ids:
                    self._active_page[session_id] = ids[-1]
                else:
                    self._active_page.pop(session_id, None)
            return {"closed": True, "page_id": page_id}

    def click_ref(
        self,
        session_id: str,
        page_id: str,
        *,
        ref: str,
        button: str = "left",
        click_count: int = 1,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._get_page(session_id, page_id)
            cur = rec.history[rec.history_idx]
            for elem in cur["elements"]:
                if elem.get("ref") == ref:
                    if elem.get("disabled"):
                        raise BrowserToolError("element_disabled", f"Element {ref} is disabled.", details={"ref": ref})
                    next_url = elem.get("navigate_to")
                    if isinstance(next_url, str) and next_url:
                        self.navigate_page(session_id, page_id, url=next_url, action="goto")
                        cur = rec.history[rec.history_idx]
                    return {"clicked": True, "page_id": page_id, "ref": ref, "button": button, "click_count": click_count, "url": cur["url"]}
            raise BrowserToolError("element_not_found", f"Element {ref} not found.", details={"ref": ref})

    def type_ref(
        self,
        session_id: str,
        page_id: str,
        *,
        ref: str,
        text: str,
        submit: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._get_page(session_id, page_id)
            cur = rec.history[rec.history_idx]
            for elem in cur["elements"]:
                if elem.get("ref") == ref:
                    if elem.get("disabled"):
                        raise BrowserToolError("element_disabled", f"Element {ref} is disabled.", details={"ref": ref})
                    elem["value"] = text
                    if not submit:
                        return {"typed": True, "page_id": page_id, "ref": ref, "submit": False}
                    if is_multiline_element(elem):
                        elem["value"] = f"{text}\n"
                        return {
                            "typed": True,
                            "page_id": page_id,
                            "ref": ref,
                            "submit": True,
                            "submitted": False,
                            "outcome": "newline_inserted",
                            "navigated": False,
                            "changed": True,
                            "default_prevented": False,
                            "multiline": True,
                            "url": cur["url"],
                        }
                    submit_action = str(elem.get("submit_action") or "")
                    if submit_action == "prevent_change":
                        elem["submit_count"] = int(elem.get("submit_count", 0)) + 1
                        elem["status_text"] = "blocked"
                        return {
                            "typed": True,
                            "page_id": page_id,
                            "ref": ref,
                            "submit": True,
                            "submitted": False,
                            "outcome": "page_changed",
                            "navigated": False,
                            "changed": True,
                            "submit_fired": True,
                            "default_prevented": True,
                            "multiline": False,
                            "url": cur["url"],
                        }
                    if submit_action == "prevent_silent":
                        elem["submit_count"] = int(elem.get("submit_count", 0)) + 1
                        return {
                            "typed": True,
                            "page_id": page_id,
                            "ref": ref,
                            "submit": True,
                            "submitted": False,
                            "outcome": "no_effect",
                            "navigated": False,
                            "changed": False,
                            "submit_fired": True,
                            "default_prevented": True,
                            "multiline": False,
                            "url": cur["url"],
                        }
                    next_url = elem.get("navigate_to")
                    if submit_action != "none" and isinstance(next_url, str) and next_url:
                        elem["submit_count"] = int(elem.get("submit_count", 0)) + 1
                        self.navigate_page(session_id, page_id, url=next_url, action="goto")
                        new_cur = rec.history[rec.history_idx]
                        return {
                            "typed": True,
                            "page_id": page_id,
                            "ref": ref,
                            "submit": True,
                            "submitted": True,
                            "outcome": "navigated",
                            "navigated": True,
                            "changed": True,
                            "submit_fired": True,
                            "default_prevented": False,
                            "multiline": False,
                            "url": new_cur["url"],
                        }
                    return {
                        "typed": True,
                        "page_id": page_id,
                        "ref": ref,
                        "submit": True,
                        "submitted": False,
                        "outcome": "no_effect",
                        "navigated": False,
                        "changed": False,
                        "submit_fired": False,
                        "default_prevented": False,
                        "multiline": False,
                        "url": cur["url"],
                    }
            raise BrowserToolError("element_not_found", f"Element {ref} not found.", details={"ref": ref})

    def scroll_page(
        self,
        session_id: str,
        page_id: str,
        *,
        delta_x: int = 0,
        delta_y: int = 400,
        ref: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._get_page(session_id, page_id)
            rec.scroll_y = max(0, rec.scroll_y + int(delta_y))
            return {"scrolled": True, "page_id": page_id, "delta_x": int(delta_x), "delta_y": int(delta_y), "scroll_y": rec.scroll_y, "ref": ref}

    def get_page_summary(self, session_id: str, page_id: str | None = None) -> dict[str, Any]:
        with self._lock:
            ids = list(self._session_pages.get(session_id, ()))
            active_id = self._active_page.get(session_id) if self._active_page.get(session_id) in ids else (ids[-1] if ids else None)
            target_id = page_id if (page_id and page_id in self._pages) else active_id
            if target_id is None:
                return {"page_id": None, "url": "about:blank", "title": "No Open Page", "elements": []}
            rec = self._get_page(session_id, target_id)
            cur = rec.history[rec.history_idx]
            return {
                "page_id": target_id,
                "url": cur["url"],
                "title": cur["title"],
                "elements": [dict(e) for e in cur["elements"]],
            }

    def console_messages(
        self,
        session_id: str,
        page_id: str,
        *,
        level: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clamped = max(1, min(int(limit), MAX_DEBUG_BUFFER_SIZE))
        norm = (level or "").strip().lower()
        if norm == "warn":
            norm = "warning"
        with self._lock:
            rec = self._get_page(session_id, page_id)
            items = list(rec.console_messages)
        if norm and norm != "all":
            items = [item for item in items if item.get("level") == norm]
        return [dict(item) for item in items[-clamped:]]

    def network_requests(
        self,
        session_id: str,
        page_id: str,
        *,
        limit: int = 50,
        resource_type: str | None = None,
    ) -> list[dict[str, Any]]:
        clamped = max(1, min(int(limit), MAX_DEBUG_BUFFER_SIZE))
        norm_type = (resource_type or "").strip().lower()
        with self._lock:
            rec = self._get_page(session_id, page_id)
            items = list(rec.network_requests)
        if norm_type and norm_type != "all":
            items = [item for item in items if str(item.get("resource_type", "")).lower() == norm_type]
        return [dict(item) for item in items[-clamped:]]

    def select_page(self, session_id: str, page_id: str) -> dict[str, Any]:
        with self._lock:
            rec = self._get_page(session_id, page_id)
            self._active_page[session_id] = page_id
            cur = rec.history[rec.history_idx]
            return {"page_id": page_id, "url": cur["url"], "title": cur["title"], "active": True}

    def press_key(
        self,
        session_id: str,
        page_id: str,
        *,
        key: str,
        modifiers: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._get_page(session_id, page_id)
            rec.pressed_keys.append({"key": key, "modifiers": list(modifiers)})
            return {"pressed": True, "page_id": page_id, "key": key, "modifiers": list(modifiers)}

    def evaluate_js(
        self,
        session_id: str,
        page_id: str,
        *,
        expression: str,
        timeout_seconds: float = 5.0,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self._get_page(session_id, page_id)
            cur = rec.history[rec.history_idx]
        if self._eval_handler is not None:
            raw_val = self._eval_handler(session_id, page_id, expression, timeout_seconds)
        elif expression in ("document.title", "String(document.title || '')"):
            raw_val = cur["title"]
        elif expression in ("window.location.href", "location.href"):
            raw_val = cur["url"]
        else:
            try:
                raw_val = ast.literal_eval(expression)
            except (ValueError, SyntaxError):
                raw_val = f"stub:{expression}"
        sanitized, truncated = sanitize_debug_value(raw_val, max_bytes=MAX_EVAL_RESULT_BYTES)
        return {
            "page_id": page_id,
            "result": sanitized,
            "type": type(raw_val).__name__,
            "truncated": truncated,
        }


def phase1_tool_definitions() -> list[dict[str, Any]]:
    """Return minimal and bounded interaction MCP tool schemas."""
    return [
        {
            "name": "browser_open",
            "description": "Open a new page tab inside the session's isolated browser context.",
            "inputSchema": {
                "type": "object",
                "properties": {"url": {"type": "string", "default": "about:blank"}},
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_navigate",
            "description": "Navigate an existing page via goto, back, forward, or reload.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "url": {"type": "string"},
                    "action": {"type": "string", "enum": ["goto", "back", "forward", "reload"], "default": "goto"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_screenshot",
            "description": "Capture an in-memory PNG screenshot of the page (max edge <= 1600px).",
            "inputSchema": {
                "type": "object",
                "required": ["page_id"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "full_page": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_snapshot",
            "description": "Return sanitized accessibility tree elements with stable refs (passwords redacted).",
            "inputSchema": {
                "type": "object",
                "required": ["page_id"],
                "properties": {"page_id": {"type": "string", "minLength": 1}},
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_pages",
            "description": "List open browser pages inside the current workbench session.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "browser_close",
            "description": "Close an open page inside the current workbench session.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id"],
                "properties": {"page_id": {"type": "string", "minLength": 1}},
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_request_human_takeover",
            "description": (
                "Pause automation, enforce the human-takeover barrier, and notify the user "
                "(login/CAPTCHA/payment). By default (timeout_seconds=0), returns immediately with "
                "awaiting_human status and handback guidance; pass a short positive timeout_seconds "
                f"(capped at {int(MAX_TAKEOVER_WAIT_SECONDS)}s) to wait briefly for handback."
            ),
            "inputSchema": {
                "type": "object",
                "required": ["reason"],
                "properties": {
                    "page_id": {"type": "string"},
                    "reason": {"type": "string", "minLength": 1},
                    "prompt": {"type": "string"},
                    "timeout_seconds": {
                        "type": "number",
                        "minimum": 0,
                        "maximum": MAX_TAKEOVER_WAIT_SECONDS,
                        "default": DEFAULT_TAKEOVER_WAIT_SECONDS,
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_click",
            "description": "Click an accessible element identified by ref from browser_snapshot.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id", "ref"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "ref": {"type": "string", "minLength": 1},
                    "button": {"type": "string", "enum": ["left", "right"], "default": "left"},
                    "click_count": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_type",
            "description": "Type text into an input element identified by ref. With submit=true on single-line inputs, requires host human confirmation and reports the actual outcome without retrying; on multiline inputs, inserts a newline instead of submitting.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id", "ref", "text"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "ref": {"type": "string", "minLength": 1},
                    "text": {"type": "string"},
                    "submit": {"type": "boolean", "default": False},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_scroll",
            "description": "Scroll the viewport or target element vertically or horizontally.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "delta_x": {"type": "integer", "default": 0},
                    "delta_y": {"type": "integer", "default": 400},
                    "ref": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_wait",
            "description": "Wait briefly for page stability (aborts immediately on human takeover).",
            "inputSchema": {
                "type": "object",
                "required": ["page_id"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "ms": {"type": "integer", "minimum": 10, "maximum": 10000, "default": 250},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_console_messages",
            "description": "Read redacted console messages from the page's bounded ring buffer.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "level": {
                        "type": "string",
                        "enum": ["all", "log", "info", "warning", "error", "debug"],
                        "default": "all",
                    },
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_network_requests",
            "description": "Read recent network request summaries (URL/method/status/type/duration) without cookies, Authorization, or bodies.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "resource_type": {"type": "string"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_select_page",
            "description": "Switch the active tab within the current workbench session.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id"],
                "properties": {"page_id": {"type": "string", "minLength": 1}},
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_press_key",
            "description": "Send a keyboard key or shortcut to the currently focused element.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id", "key"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "key": {"type": "string", "minLength": 1},
                    "modifiers": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["ctrl", "alt", "shift", "meta"]},
                        "default": [],
                    },
                },
                "additionalProperties": False,
            },
        },
        {
            "name": "browser_evaluate",
            "description": "Evaluate a bounded read-only JavaScript expression and return a redacted serializable summary.",
            "inputSchema": {
                "type": "object",
                "required": ["page_id", "expression"],
                "properties": {
                    "page_id": {"type": "string", "minLength": 1},
                    "expression": {"type": "string", "minLength": 1, "maxLength": 4096},
                    "timeout_seconds": {"type": "number", "minimum": 0.1, "maximum": 10.0, "default": 5.0},
                },
                "additionalProperties": False,
            },
        },
    ]


class McpToolDispatcher:
    """Dispatches MCP tools under full human-takeover barriers."""

    def __init__(
        self,
        *,
        engine: BrowserPageEngine,
        takeover: TakeoverStateMachine,
        notifications: NotificationCoordinator | None = None,
        on_session_state_change: Callable[[str, dict[str, Any]], None] | None = None,
        submit_confirmer: Callable[[str, str, str, str], bool] | None = None,
    ) -> None:
        self._engine = engine
        self._takeover = takeover
        self._notifications = notifications
        self._on_session_state_change = on_session_state_change
        self._submit_confirmer = submit_confirmer
        self._logs: list[str] = []
        self._log_lock = threading.Lock()

    def _emit_session_state(self, session_id: str, **extra: Any) -> None:
        if self._on_session_state_change is None:
            return
        payload = dict(self._takeover.snapshot_state(session_id))
        for k, v in extra.items():
            if v is not None:
                payload[k] = v
        try:
            self._on_session_state_change(session_id, payload)
        except Exception:  # noqa: BLE001 - UI sync must never break MCP dispatch
            pass

    def _log(self, event: str, **fields: Any) -> None:
        # Never log URLs, titles, screenshots, cookies, typed text, or bearer tokens.
        pairs = " ".join(f"{k}={v}" for k, v in sorted(fields.items()) if v is not None)
        line = f"{event} {pairs}".strip()
        with self._log_lock:
            self._logs.append(line)
            if len(self._logs) > 300:
                del self._logs[:-300]

    @property
    def logs(self) -> list[str]:
        """Return safe English MCP execution logs without page body or screenshots."""
        with self._log_lock:
            return list(self._logs)

    def list_tools(self) -> list[dict[str, Any]]:
        """Return MCP tool definitions."""
        return phase1_tool_definitions()

    def _require_str(self, args: dict[str, Any], key: str) -> str:
        val = args.get(key)
        if not isinstance(val, str) or not val.strip():
            raise BrowserToolError("invalid_argument", f"Argument '{key}' must be a non-empty string.", details={"field": key})
        return val.strip()

    def _maybe_trigger_sensitive_takeover(self, session_id: str, page_id: str) -> str | None:
        summary = self._engine.get_page_summary(session_id, page_id)
        reason = detect_sensitive_reason(
            url=str(summary.get("url", "")),
            title=str(summary.get("title", "")),
            elements=summary.get("elements", ()),
        )
        if reason is None:
            return None
        newly_entered = self._takeover.trigger_awaiting_human(session_id, reason=reason, page_id=page_id)
        if newly_entered and self._notifications is not None:
            self._notifications.emit_takeover_required(session_id, reason=reason)
        return reason

    def call_tool(self, session_id: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Invoke a single MCP tool for a session and return an MCP tools/call result dict."""
        args = dict(arguments or {})
        try:
            if tool_name == "browser_request_human_takeover":
                return self._handle_request_takeover(session_id, args)

            page_id_arg = args.get("page_id") if isinstance(args.get("page_id"), str) else None
            lease = self._takeover.begin_tool_execution(session_id, tool_name, page_id=page_id_arg)
            payload: dict[str, Any]
            completed = False
            pending_exc: BrowserToolError | None = None
            try:
                payload = self._dispatch_inner(session_id, tool_name, args, lease.cancel_event)
            except BrowserToolError as exc:
                pending_exc = exc
                raise
            finally:
                try:
                    self._takeover.complete_tool_execution(session_id, lease)
                except BrowserToolError:
                    if pending_exc is None:
                        raise
                else:
                    completed = pending_exc is None
            if completed and (
                tool_name in ("browser_open", "browser_navigate", "browser_click")
                or (tool_name == "browser_type" and bool(args.get("submit", False)))
            ):
                sc = payload.get("structuredContent")
                if isinstance(sc, dict) and isinstance(sc.get("page_id"), str):
                    reason = self._maybe_trigger_sensitive_takeover(session_id, sc["page_id"])
                    sc["control_state"] = self._takeover.snapshot_state(session_id)["state"]
                    sc["takeover_required"] = reason is not None
                    sc["reason"] = reason
                    payload["content"] = [{"type": "text", "text": json.dumps(sc, ensure_ascii=False)}]
                    if reason is not None:
                        self._log("mcp_tool_sensitive_signal", sid=session_id, tool=tool_name, reason=reason)
                    self._emit_session_state(
                        session_id,
                        page_id=sc.get("page_id"),
                        url=sc.get("url"),
                        title=sc.get("title"),
                    )
            elif completed and tool_name in ("browser_close", "browser_select_page"):
                sc = payload.get("structuredContent") if isinstance(payload.get("structuredContent"), dict) else {}
                self._emit_session_state(
                    session_id,
                    page_id=sc.get("page_id") if tool_name == "browser_select_page" else None,
                    url=sc.get("url") if tool_name == "browser_select_page" else None,
                    title=sc.get("title") if tool_name == "browser_select_page" else None,
                )
            return payload
        except BrowserToolError as exc:
            self._log("mcp_tool_error", sid=session_id, tool=tool_name, code=exc.code)
            return exc.to_mcp_result()

    def _dispatch_inner(
        self,
        session_id: str,
        tool_name: str,
        args: dict[str, Any],
        cancel_event: threading.Event,
    ) -> dict[str, Any]:
        if tool_name == "browser_open":
            url = str(args.get("url") or "about:blank")
            res = self._engine.open_page(session_id, url=url)
            self._takeover.mark_agent_active(session_id, page_id=res["page_id"])
            out = {
                "page_id": res["page_id"],
                "url": sanitize_url(res["url"]),
                "title": res["title"],
                "control_state": self._takeover.snapshot_state(session_id)["state"],
                "takeover_required": False,
                "reason": None,
            }
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=res["page_id"])
            return {"content": [{"type": "text", "text": f"Opened page {res['page_id']}."}], "structuredContent": out, "isError": False}

        if tool_name == "browser_navigate":
            page_id = self._require_str(args, "page_id")
            action = str(args.get("action") or "goto")
            url = args.get("url") if isinstance(args.get("url"), str) else None
            res = self._engine.navigate_page(session_id, page_id, url=url, action=action)
            out = {
                "page_id": res["page_id"],
                "url": sanitize_url(res["url"]),
                "title": res["title"],
                "control_state": self._takeover.snapshot_state(session_id)["state"],
                "takeover_required": False,
                "reason": None,
            }
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id)
            return {"content": [{"type": "text", "text": f"Navigated page {page_id}."}], "structuredContent": out, "isError": False}

        if tool_name == "browser_screenshot":
            page_id = self._require_str(args, "page_id")
            full_page = bool(args.get("full_page", False))
            raw_png = self._engine.screenshot_png(session_id, page_id, full_page=full_page)
            clamped_png, width, height = clamp_png_max_edge(raw_png, max_edge=MAX_SCREENSHOT_EDGE_PX)
            if cancel_event.is_set():
                raise BrowserToolError("user_takeover", "Screenshot cancelled due to human takeover.", retryable=True)
            encoded = base64.b64encode(clamped_png).decode("ascii")
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id, w=width, h=height, bytes=len(clamped_png))
            return {
                "content": [
                    {"type": "image", "data": encoded, "mimeType": "image/png"},
                    {
                        "type": "text",
                        "text": json.dumps(
                            {
                                "page_id": page_id,
                                "mime_type": "image/png",
                                "width": width,
                                "height": height,
                                "byte_len": len(clamped_png),
                                "persisted": False,
                            },
                            ensure_ascii=False,
                        ),
                    },
                ],
                "structuredContent": {
                    "page_id": page_id,
                    "mime_type": "image/png",
                    "width": width,
                    "height": height,
                    "byte_len": len(clamped_png),
                    "persisted": False,
                },
                "isError": False,
            }

        if tool_name == "browser_snapshot":
            page_id = self._require_str(args, "page_id")
            snap = self._engine.snapshot_a11y(session_id, page_id)
            sanitized_elems = [sanitize_element_for_agent(item) for item in snap.get("elements", ())]
            out = {
                "page_id": page_id,
                "url": sanitize_url(str(snap.get("url", "about:blank"))),
                "title": str(snap.get("title", "")),
                "elements": sanitized_elems,
            }
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id, nodes=len(sanitized_elems))
            return {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "structuredContent": out, "isError": False}

        if tool_name == "browser_pages":
            pages = [
                {
                    "page_id": item["page_id"],
                    "url": sanitize_url(str(item.get("url", "about:blank"))),
                    "title": str(item.get("title", "")),
                    "active": bool(item.get("active", False)),
                }
                for item in self._engine.list_pages(session_id)
            ]
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, count=len(pages))
            out = {"pages": pages}
            return {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "structuredContent": out, "isError": False}

        if tool_name == "browser_close":
            page_id = self._require_str(args, "page_id")
            res = self._engine.close_page(session_id, page_id)
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id)
            return {"content": [{"type": "text", "text": f"Closed page {page_id}."}], "structuredContent": res, "isError": False}

        if tool_name == "browser_click":
            page_id = self._require_str(args, "page_id")
            ref = self._require_str(args, "ref")
            button = str(args.get("button") or "left")
            click_count = int(args.get("click_count", 1))
            res = self._engine.click_ref(session_id, page_id, ref=ref, button=button, click_count=click_count)
            out = {
                "clicked": True,
                "page_id": page_id,
                "ref": ref,
                "url": sanitize_url(str(res.get("url", "about:blank"))),
                "takeover_required": False,
                "reason": None,
            }
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id)
            return {"content": [{"type": "text", "text": f"Clicked {ref}."}], "structuredContent": out, "isError": False}

        if tool_name == "browser_type":
            page_id = self._require_str(args, "page_id")
            ref = self._require_str(args, "ref")
            text = args.get("text")
            if not isinstance(text, str):
                raise BrowserToolError("invalid_argument", "Argument 'text' must be a string.", details={"field": "text"})
            submit = bool(args.get("submit", False))
            summary = self._engine.get_page_summary(session_id, page_id)
            elements = summary.get("elements", ())
            sensitive_reason = detect_sensitive_reason(
                url=str(summary.get("url", "")),
                title=str(summary.get("title", "")),
                elements=elements,
            )
            if sensitive_reason is not None:
                newly_entered = self._takeover.trigger_awaiting_human(
                    session_id,
                    reason=sensitive_reason,
                    page_id=page_id,
                )
                if newly_entered and self._notifications is not None:
                    self._notifications.emit_takeover_required(session_id, reason=sensitive_reason)
                self._emit_session_state(session_id, page_id=page_id)
                self._log("mcp_tool_sensitive_signal", sid=session_id, tool=tool_name, reason=sensitive_reason)
                raise BrowserToolError(
                    "user_takeover",
                    f"Sensitive page or field ({sensitive_reason}) requires human takeover; typing and submission were blocked.",
                    retryable=True,
                    details={
                        "page_id": page_id,
                        "ref": ref,
                        "reason": sensitive_reason,
                        "state": ControlState.AWAITING_HUMAN.value,
                    },
                )
            target_elem = next((e for e in elements if isinstance(e, dict) and e.get("ref") == ref), None)
            if submit and not (target_elem is not None and is_multiline_element(target_elem)):
                approved = self._takeover.consume_submit_grant(session_id, page_id=page_id, ref=ref)
                if not approved and self._submit_confirmer is not None:
                    approved = bool(self._submit_confirmer(session_id, page_id, ref, str(summary.get("url", ""))))
                if not approved:
                    newly_entered = self._takeover.trigger_awaiting_human(
                        session_id,
                        reason="form_submit",
                        page_id=page_id,
                    )
                    if newly_entered and self._notifications is not None:
                        self._notifications.emit_takeover_required(session_id, reason="form_submit")
                    self._emit_session_state(session_id, page_id=page_id)
                    self._log("mcp_tool_confirmation_required", sid=session_id, tool=tool_name, page_id=page_id)
                    raise BrowserToolError(
                        "confirmation_required",
                        "Form submission requires explicit human confirmation; nothing was submitted. Do not retry automatically.",
                        retryable=False,
                        details={
                            "page_id": page_id,
                            "ref": ref,
                            "action": "submit",
                            "state": ControlState.AWAITING_HUMAN.value,
                        },
                    )
            res = dict(self._engine.type_ref(session_id, page_id, ref=ref, text=text, submit=submit))
            if "url" in res and isinstance(res["url"], str):
                res["url"] = sanitize_url(res["url"])
            outcome = str(res.get("outcome") or "")
            if not submit:
                message = f"Typed into {ref}."
            elif outcome == "navigated":
                message = f"Typed into {ref} and submitted; page navigated to {res.get('url', '')}."
            elif outcome == "newline_inserted":
                message = f"Typed into {ref}; multiline input inserted a newline instead of submitting."
            elif outcome == "page_changed":
                message = (
                    f"Typed into {ref} and sent Enter; page did not navigate, though page content changed "
                    f"(default_prevented={bool(res.get('default_prevented'))}). Submission was not retried."
                )
            elif outcome == "no_effect":
                message = (
                    f"Typed into {ref} and sent Enter; no navigation or visible page change occurred "
                    f"(default_prevented={bool(res.get('default_prevented'))}). Submission was not retried."
                )
            else:
                message = f"Typed into {ref}; submission outcome was unconfirmed. Submission was not retried."
            if submit:
                res["message"] = message
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id, char_len=len(text), outcome=outcome or None)
            return {"content": [{"type": "text", "text": message}], "structuredContent": res, "isError": False}

        if tool_name == "browser_scroll":
            page_id = self._require_str(args, "page_id")
            delta_x = int(args.get("delta_x", 0))
            delta_y = int(args.get("delta_y", 400))
            ref = args.get("ref") if isinstance(args.get("ref"), str) else None
            res = self._engine.scroll_page(session_id, page_id, delta_x=delta_x, delta_y=delta_y, ref=ref)
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id)
            return {"content": [{"type": "text", "text": f"Scrolled page {page_id}."}], "structuredContent": res, "isError": False}

        if tool_name == "browser_wait":
            page_id = self._require_str(args, "page_id")
            # Validate page ownership first before sleeping.
            self._engine.get_page_summary(session_id, page_id)
            wait_ms = max(10, min(int(args.get("ms", 250)), MAX_WAIT_STEP_MS))
            deadline = time.monotonic() + (wait_ms / 1000.0)
            while True:
                if cancel_event.is_set():
                    raise BrowserToolError("user_takeover", "Wait aborted because human takeover started.", retryable=True)
                rem = deadline - time.monotonic()
                if rem <= 0:
                    break
                cancel_event.wait(timeout=min(0.05, rem))
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id, wait_ms=wait_ms)
            return {
                "content": [{"type": "text", "text": f"Waited {wait_ms}ms."}],
                "structuredContent": {"waited": True, "page_id": page_id, "ms": wait_ms},
                "isError": False,
            }

        if tool_name == "browser_console_messages":
            page_id = self._require_str(args, "page_id")
            raw_level = str(args.get("level") or "all").strip().lower()
            if raw_level == "warn":
                raw_level = "warning"
            if raw_level not in ALLOWED_CONSOLE_LEVELS:
                raise BrowserToolError("invalid_argument", f"Unsupported console level: {raw_level}", details={"field": "level"})
            raw_limit = args.get("limit", 50)
            if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
                raise BrowserToolError("invalid_argument", "Argument 'limit' must be an integer.", details={"field": "limit"})
            limit = max(1, min(raw_limit, MAX_DEBUG_BUFFER_SIZE))
            rows = self._engine.console_messages(session_id, page_id, level=raw_level, limit=limit)
            sanitized_rows = [
                {
                    "level": sanitize_debug_text(str(item.get("level", "log")), limit=16),
                    "text": sanitize_debug_text(str(item.get("text", "")), limit=512),
                    "timestamp": item.get("timestamp"),
                    "source": sanitize_debug_text(str(item.get("source", "console")), limit=32),
                }
                for item in rows
            ]
            out = {"page_id": page_id, "messages": sanitized_rows, "count": len(sanitized_rows)}
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id, count=len(sanitized_rows))
            return {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "structuredContent": out, "isError": False}

        if tool_name == "browser_network_requests":
            page_id = self._require_str(args, "page_id")
            resource_type = args.get("resource_type") if isinstance(args.get("resource_type"), str) else None
            raw_limit = args.get("limit", 50)
            if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
                raise BrowserToolError("invalid_argument", "Argument 'limit' must be an integer.", details={"field": "limit"})
            limit = max(1, min(raw_limit, MAX_DEBUG_BUFFER_SIZE))
            rows = self._engine.network_requests(session_id, page_id, limit=limit, resource_type=resource_type)
            sanitized_rows = [sanitize_network_entry(item) for item in rows]
            out = {"page_id": page_id, "requests": sanitized_rows, "count": len(sanitized_rows)}
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id, count=len(sanitized_rows))
            return {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "structuredContent": out, "isError": False}

        if tool_name == "browser_select_page":
            page_id = self._require_str(args, "page_id")
            res = self._engine.select_page(session_id, page_id)
            self._takeover.mark_agent_active(session_id, page_id=res["page_id"])
            out = {
                "page_id": res["page_id"],
                "url": sanitize_url(str(res.get("url", "about:blank"))),
                "title": sanitize_debug_text(str(res.get("title", "")), limit=160),
                "active": True,
            }
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id)
            return {"content": [{"type": "text", "text": f"Selected page {page_id}."}], "structuredContent": out, "isError": False}

        if tool_name == "browser_press_key":
            page_id = self._require_str(args, "page_id")
            key, modifiers = validate_press_key_args(args.get("key"), args.get("modifiers"))
            res = self._engine.press_key(session_id, page_id, key=key, modifiers=modifiers)
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id, mods=len(modifiers))
            return {"content": [{"type": "text", "text": f"Pressed {key}."}], "structuredContent": res, "isError": False}

        if tool_name == "browser_evaluate":
            if self._takeover.is_evaluate_disabled(session_id):
                raise BrowserToolError(
                    "evaluate_blocked",
                    "JavaScript evaluation is permanently disabled for sessions or profiles after human takeover.",
                    details={"reason": "human_takeover_disabled"},
                )
            page_id = self._require_str(args, "page_id")
            expression = validate_evaluate_expression(args.get("expression"))
            raw_timeout = args.get("timeout_seconds", 5.0)
            if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
                raise BrowserToolError("invalid_argument", "Argument 'timeout_seconds' must be a number.", details={"field": "timeout_seconds"})
            timeout_s = max(MIN_EVAL_TIMEOUT_SECONDS, min(float(raw_timeout), MAX_EVAL_TIMEOUT_SECONDS))
            res = self._engine.evaluate_js(session_id, page_id, expression=expression, timeout_seconds=timeout_s)
            if cancel_event.is_set():
                raise BrowserToolError("user_takeover", "Evaluation cancelled due to human takeover.", retryable=True)
            sanitized_result, extra_truncated = sanitize_debug_value(res.get("result"), max_bytes=MAX_EVAL_RESULT_BYTES)
            out = {
                "page_id": page_id,
                "result": sanitized_result,
                "type": sanitize_debug_text(str(res.get("type", "undefined")), limit=32),
                "truncated": bool(res.get("truncated", False)) or extra_truncated,
            }
            self._log("mcp_tool_ok", sid=session_id, tool=tool_name, page_id=page_id, truncated=out["truncated"])
            return {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}], "structuredContent": out, "isError": False}

        raise BrowserToolError("method_not_found", f"Unknown tool: {tool_name}", details={"tool": tool_name})

    def _handle_request_takeover(self, session_id: str, args: dict[str, Any]) -> dict[str, Any]:
        reason = self._require_str(args, "reason")
        page_id = args.get("page_id") if isinstance(args.get("page_id"), str) and args["page_id"].strip() else None
        raw_timeout = args.get("timeout_seconds", DEFAULT_TAKEOVER_WAIT_SECONDS)
        if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
            raise BrowserToolError(
                "invalid_argument",
                "Argument 'timeout_seconds' must be a non-negative number.",
                details={"field": "timeout_seconds"},
            )
        timeout_val = float(raw_timeout)
        if not math.isfinite(timeout_val) or timeout_val < 0.0:
            raise BrowserToolError(
                "invalid_argument",
                "Argument 'timeout_seconds' must be a finite non-negative number.",
                details={"field": "timeout_seconds"},
            )
        timeout_seconds = min(timeout_val, MAX_TAKEOVER_WAIT_SECONDS)

        if timeout_seconds <= 0.0:
            newly_entered = self._takeover.trigger_awaiting_human(
                session_id,
                reason=reason,
                page_id=page_id,
            )
            if newly_entered and self._notifications is not None:
                self._notifications.emit_takeover_required(session_id, reason=reason)
            self._emit_session_state(session_id, page_id=page_id)
            snap = self._takeover.snapshot_state(session_id)
            state_value = str(snap["state"])
            self._log("takeover_request_async", sid=session_id, reason=reason, state=state_value)
            out = {
                "status": state_value,
                "state": state_value,
                "session_id": session_id,
                "page_id": page_id or snap.get("active_page_id"),
                "reason": snap.get("reason") or reason,
                "takeover_required": True,
                "waited": False,
                "timeout_seconds": 0.0,
                "max_wait_seconds": MAX_TAKEOVER_WAIT_SECONDS,
                "next_action": (
                    "Wait for the user to finish and hand control back via /control (action=handback), "
                    "or call browser_request_human_takeover with a short timeout_seconds (<=20s) to check. "
                    "Do not call navigate, click, type, or close while awaiting_human or human_takeover is active."
                ),
            }
            return {
                "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                "structuredContent": out,
                "isError": False,
            }

        # Register the waiter before publishing state so an early handback cannot be missed.
        _newly_entered, waiter = self._takeover.begin_awaiting_human_wait(
            session_id,
            reason=reason,
            page_id=page_id,
        )
        awaited = False
        try:
            if self._notifications is not None and not waiter.is_resolved:
                self._notifications.emit_takeover_required(session_id, reason=reason)
            self._emit_session_state(session_id, page_id=page_id)
            self._log("takeover_request_waiting", sid=session_id, reason=reason)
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
        if outcome == "timeout":
            self._emit_session_state(session_id, page_id=page_id)

        if outcome == "handed_back":
            page_summary = self._engine.get_page_summary(session_id, page_id)
            sanitized = build_sanitized_handback_summary(
                session_id=session_id,
                page_id=page_summary.get("page_id"),
                url=str(page_summary.get("url", "about:blank")),
                title=str(page_summary.get("title", "")),
                elements=page_summary.get("elements", ()),
                human_note=handback_note,
            )
            self._log("takeover_request_handed_back", sid=session_id, elements=sanitized["visible_elements_count"])
            out = {
                "status": "handed_back",
                "state": ControlState.AGENT_ACTIVE.value,
                "summary": sanitized,
            }
            return {
                "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                "structuredContent": out,
                "isError": False,
            }

        if outcome == "cancelled":
            raise BrowserToolError(
                "cancelled",
                "Human takeover request was cancelled before handback.",
                retryable=True,
                details={"session_id": session_id, "outcome": outcome},
            )

        raise BrowserToolError(
            "timeout",
            "Timed out waiting for human takeover handback.",
            retryable=True,
            details={"session_id": session_id, "outcome": outcome},
        )
