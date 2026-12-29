"""CDP Page.startScreencast relay with 1-frame latest-slot backpressure over SSE."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from typing import Any

from .cdp_channel import CdpTransportPort

_LOG = logging.getLogger("browser_host.session.stream")

DEFAULT_DESKTOP_TIER = {"format": "jpeg", "quality": 75, "maxWidth": 1280, "maxHeight": 900, "everyNthFrame": 1}
MOBILE_RELAY_TIER = {"format": "jpeg", "quality": 50, "maxWidth": 720, "maxHeight": 1280, "everyNthFrame": 2}
MOBILE_MAX_FRAME_B64_BYTES = 100 * 1024
DEFAULT_KEEPALIVE_S = 15.0


@dataclass(frozen=True)
class ScreencastFrame:
    seq: int
    data_b64: str
    fmt: str
    metadata: dict[str, Any]
    dropped_before: int
    width: int | None = None
    height: int | None = None


class LatestFrameSlot:
    """Single-slot latest-frame ring buffer protecting slow SSE consumers."""

    def __init__(self, *, max_b64_bytes: int | None = None) -> None:
        self._cond = threading.Condition()
        self._seq = 0
        self._latest: ScreencastFrame | None = None
        self._dropped_total = 0
        self._closed = False
        self._max_b64_bytes = max_b64_bytes

    @property
    def dropped_total(self) -> int:
        with self._cond:
            return self._dropped_total

    def publish(
        self,
        data_b64: str,
        fmt: str,
        metadata: dict[str, Any],
        *,
        width: int | None = None,
        height: int | None = None,
    ) -> bool:
        if self._max_b64_bytes is not None and len(data_b64.encode("ascii", "ignore")) > self._max_b64_bytes:
            with self._cond:
                self._dropped_total += 1
            return False
        with self._cond:
            if self._closed:
                return False
            if self._latest is not None:
                self._dropped_total += 1
            self._seq += 1
            self._latest = ScreencastFrame(
                seq=self._seq,
                data_b64=data_b64,
                fmt=fmt,
                metadata=metadata,
                dropped_before=self._dropped_total,
                width=width,
                height=height,
            )
            self._cond.notify_all()
            return True

    def take_next(self, timeout_s: float = DEFAULT_KEEPALIVE_S) -> ScreencastFrame | None:
        with self._cond:
            if self._latest is None and not self._closed:
                self._cond.wait(timeout=max(0.05, timeout_s))
            if self._closed:
                return None
            frame = self._latest
            self._latest = None
            return frame

    def wake(self) -> None:
        with self._cond:
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._latest = None
            self._cond.notify_all()


class ScreencastRelay:
    """Manage CDP screencast start/stop refcounts and 1-frame subscriber slots."""

    def __init__(
        self,
        transport: CdpTransportPort,
        *,
        session_lookup=None,
    ) -> None:
        self._cdp = transport
        self._session_lookup = session_lookup
        self._lock = threading.Lock()
        self._subscribers: dict[str, dict[int, LatestFrameSlot]] = {}
        self._state_subscribers: dict[str, dict[int, list[dict[str, Any]]]] = {}
        self._session_tiers: dict[str, str] = {}
        self._session_viewports: dict[str, tuple[int, int]] = {}
        self._next_sub_id = 1
        self._active_cdp_sessions: set[str] = set()
        self._session_screencast_locks: dict[str, threading.Lock] = {}
        self._unsub_frame = self._cdp.subscribe_event(
            "Page.screencastFrame", self._on_cdp_screencast_frame
        )

    def _get_session_screencast_lock(self, session_id: str) -> threading.Lock:
        with self._lock:
            lock = self._session_screencast_locks.get(session_id)
            if lock is None:
                lock = threading.Lock()
                self._session_screencast_locks[session_id] = lock
            return lock

    def close(self) -> None:
        self._unsub_frame()
        with self._lock:
            sessions = list(self._active_cdp_sessions)
            for sid_subs in self._subscribers.values():
                for slot in sid_subs.values():
                    slot.close()
            self._subscribers.clear()
            self._active_cdp_sessions.clear()
        for sid in sessions:
            with self._get_session_screencast_lock(sid):
                self._stop_cdp_screencast(sid)

    def subscriber_count(self, session_id: str) -> int:
        with self._lock:
            return len(self._subscribers.get(session_id, ()))

    def has_subscribers(self) -> bool:
        with self._lock:
            return any(bool(bucket) for bucket in self._subscribers.values())

    def _cdp_target_session(self, session_id: str) -> str | None:
        if callable(self._session_lookup):
            record = self._session_lookup(session_id)
            if record is not None:
                return getattr(record, "cdp_session_id", None)
        return None

    def _start_cdp_screencast(self, session_id: str, tier: dict[str, Any]) -> bool:
        cdp_sid = self._cdp_target_session(session_id)
        try:
            self._cdp.call(
                "Page.startScreencast",
                {
                    "format": tier["format"],
                    "quality": tier["quality"],
                    "maxWidth": tier["maxWidth"],
                    "maxHeight": tier["maxHeight"],
                    "everyNthFrame": tier["everyNthFrame"],
                },
                cdp_session_id=cdp_sid,
            )
            return True
        except Exception as exc:  # noqa: BLE001 - report degraded stream without crashing host
            _LOG.warning(
                "screencast_start_failed session=%s error=%s",
                session_id,
                type(exc).__name__,
            )
            return False

    def _stop_cdp_screencast(self, session_id: str) -> None:
        cdp_sid = self._cdp_target_session(session_id)
        try:
            self._cdp.call("Page.stopScreencast", {}, cdp_session_id=cdp_sid, timeout_s=3.0)
        except Exception as exc:  # noqa: BLE001 - best-effort stop when target closed
            _LOG.debug(
                "screencast_stop_ignored session=%s error=%s",
                session_id,
                type(exc).__name__,
            )

    def _effective_tier(self, session_id: str, tier_name: str | None = None) -> dict[str, Any]:
        with self._lock:
            resolved_name = tier_name or self._session_tiers.get(session_id, "desktop")
            vp = self._session_viewports.get(session_id)
        tier = dict(MOBILE_RELAY_TIER if resolved_name == "mobile" else DEFAULT_DESKTOP_TIER)
        if vp is not None:
            vw, vh = vp
            if resolved_name == "mobile":
                tier["maxWidth"] = min(MOBILE_RELAY_TIER["maxWidth"], max(320, int(vw)))
                tier["maxHeight"] = min(MOBILE_RELAY_TIER["maxHeight"], max(240, int(vh)))
            else:
                tier["maxWidth"] = max(320, int(vw))
                tier["maxHeight"] = max(240, int(vh))
        return tier

    def refresh_viewport_frame(
        self,
        session_id: str,
        *,
        width: int,
        height: int,
        cdp_session_id: str | None = None,
    ) -> bool:
        """Update screencast dimensions and proactively capture/push one fresh frame."""
        # Serialize screencast restart per session so concurrent resizes do not interleave stop/start.
        session_lock = self._get_session_screencast_lock(session_id)
        with session_lock:
            with self._lock:
                self._session_viewports[session_id] = (int(width), int(height))
                slots = list(self._subscribers.get(session_id, {}).values())
                tier_name = self._session_tiers.get(session_id, "desktop")
                is_active = session_id in self._active_cdp_sessions
            tier = self._effective_tier(session_id, tier_name)
            if is_active:
                self._stop_cdp_screencast(session_id)
                self._start_cdp_screencast(session_id, tier)
        target_cdp_sid = cdp_session_id or self._cdp_target_session(session_id)
        if not slots or target_cdp_sid is None:
            return False
        try:
            snap = self._cdp.call(
                "Page.captureScreenshot",
                {"format": tier["format"], "quality": tier["quality"]},
                cdp_session_id=target_cdp_sid,
                timeout_s=3.0,
            )
        except Exception as exc:  # noqa: BLE001 - best-effort frame refresh after resize
            _LOG.debug(
                "viewport_frame_capture_skipped session=%s error=%s",
                session_id,
                type(exc).__name__,
            )
            return False
        data_b64 = snap.get("data") if isinstance(snap, dict) else None
        if not isinstance(data_b64, str) or not data_b64:
            return False
        meta = {
            "deviceWidth": int(width),
            "deviceHeight": int(height),
            "viewport_width": int(width),
            "viewport_height": int(height),
        }
        published = False
        for slot in slots:
            if slot.publish(data_b64, tier["format"], meta, width=int(width), height=int(height)):
                published = True
        return published

    def _on_cdp_screencast_frame(self, event: dict[str, Any]) -> None:
        params = event.get("params") if isinstance(event, dict) else {}
        if not isinstance(params, dict):
            return
        frame_sid = params.get("sessionId")
        data_b64 = params.get("data")
        metadata = params.get("metadata") if isinstance(params.get("metadata"), dict) else {}
        cdp_sid = event.get("sessionId")
        if frame_sid is not None:
            try:
                send_async = getattr(self._cdp, "send_async", None)
                if callable(send_async):
                    send_async(
                        "Page.screencastFrameAck",
                        {"sessionId": frame_sid},
                        cdp_session_id=cdp_sid,
                    )
                else:
                    self._cdp.call(
                        "Page.screencastFrameAck",
                        {"sessionId": frame_sid},
                        cdp_session_id=cdp_sid,
                        timeout_s=2.0,
                    )
            except Exception:  # noqa: BLE001 - target may have navigated/closed
                pass
        if not isinstance(data_b64, str) or not data_b64:
            return
        raw_w = metadata.get("deviceWidth")
        raw_h = metadata.get("deviceHeight")
        with self._lock:
            target_entries: list[tuple[str, LatestFrameSlot, tuple[int, int] | None]] = []
            for logical_sid, bucket in self._subscribers.items():
                mapped_cdp_sid = self._cdp_target_session(logical_sid)
                if cdp_sid is None or mapped_cdp_sid in (None, cdp_sid):
                    vp = self._session_viewports.get(logical_sid)
                    for slot in bucket.values():
                        target_entries.append((logical_sid, slot, vp))
        for _logical_sid, slot, vp in target_entries:
            fw = int(raw_w) if isinstance(raw_w, (int, float)) and raw_w > 0 else (vp[0] if vp else None)
            fh = int(raw_h) if isinstance(raw_h, (int, float)) and raw_h > 0 else (vp[1] if vp else None)
            slot.publish(data_b64, "jpeg", metadata, width=fw, height=fh)

    def publish_state(self, session_id: str, state_payload: dict[str, Any]) -> None:
        with self._lock:
            queues = list(self._state_subscribers.get(session_id, {}).values())
            slots = list(self._subscribers.get(session_id, {}).values())
            for q in queues:
                q.append(dict(state_payload))
                if len(q) > 16:
                    del q[:-16]
        for slot in slots:
            slot.wake()

    def drain_states(self, session_id: str, sub_id: int) -> list[dict[str, Any]]:
        with self._lock:
            q = self._state_subscribers.get(session_id, {}).get(sub_id)
            if not q:
                return []
            items = list(q)
            q.clear()
            return items

    def subscribe(
        self, session_id: str, *, tier_name: str = "desktop"
    ) -> tuple[int, LatestFrameSlot, list[dict[str, Any]], bool]:
        max_bytes = MOBILE_MAX_FRAME_B64_BYTES if tier_name == "mobile" else None
        slot = LatestFrameSlot(max_b64_bytes=max_bytes)
        state_queue: list[dict[str, Any]] = []
        tier = self._effective_tier(session_id, tier_name)
        should_start = False
        session_lock = self._get_session_screencast_lock(session_id)
        with session_lock:
            with self._lock:
                sub_id = self._next_sub_id
                self._next_sub_id += 1
                self._session_tiers[session_id] = tier_name
                bucket = self._subscribers.setdefault(session_id, {})
                bucket[sub_id] = slot
                self._state_subscribers.setdefault(session_id, {})[sub_id] = state_queue
                if session_id not in self._active_cdp_sessions:
                    self._active_cdp_sessions.add(session_id)
                    should_start = True
            started_ok = True
            if should_start:
                started_ok = self._start_cdp_screencast(session_id, tier)
                if not started_ok:
                    with self._lock:
                        if not self._subscribers.get(session_id):
                            self._active_cdp_sessions.discard(session_id)
        return sub_id, slot, state_queue, started_ok

    def unsubscribe(self, session_id: str, sub_id: int) -> None:
        should_stop = False
        session_lock = self._get_session_screencast_lock(session_id)
        with session_lock:
            with self._lock:
                bucket = self._subscribers.get(session_id)
                slot = bucket.pop(sub_id, None) if bucket else None
                if bucket is not None and not bucket:
                    self._subscribers.pop(session_id, None)
                state_bucket = self._state_subscribers.get(session_id)
                if state_bucket is not None:
                    state_bucket.pop(sub_id, None)
                    if not state_bucket:
                        self._state_subscribers.pop(session_id, None)
                if not self._subscribers.get(session_id) and session_id in self._active_cdp_sessions:
                    self._active_cdp_sessions.discard(session_id)
                    self._session_tiers.pop(session_id, None)
                    should_stop = True
            if slot is not None:
                slot.close()
            if should_stop:
                self._stop_cdp_screencast(session_id)


def format_sse_event(event_name: str, data: dict[str, Any], *, event_id: int | None = None) -> bytes:
    """Encode a single SSE event block cleanly."""
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event_name}")
    lines.append(f"data: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}")
    return ("\n".join(lines) + "\n\n").encode("utf-8")
