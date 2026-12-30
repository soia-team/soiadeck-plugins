"""Session registry, per-device exclusivity lock, SSE frame relay, and capture manager."""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hashlib
import logging
from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any
import uuid

from .errors import SimulatorError
from .image_utils import MAX_SCREENSHOT_EDGE_PX, clamp_image_max_edge, clamp_png_max_edge
from .process_ledger import SimulatorProcessLedger
from .simctl_driver import (
    SimulatorBackendPort,
    SimulatorInputDriver,
    validate_bundle_id,
    validate_log_query,
    validate_open_url,
)
from .takeover_state import TakeoverStateMachine

_LOG = logging.getLogger("ios_simulator.sessions")

DEFAULT_FRAME_FPS = 2
DEFAULT_IDLE_TIMEOUT_S = 600
DEFAULT_MAX_RECORDING_DURATION_S = 600.0
DEFAULT_MAX_RECORDINGS_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
# Keep inline base64 recordings within the host PluginFrame 950,000-char limit.
MAX_ATTACH_RECORDING_BYTES = 712_500
_LOST_FAILURE_THRESHOLD = 3
_MAX_BACKOFF_S = 5.0
_MAX_SSE_QUEUE = 16


@dataclass(frozen=True)
class SimulatorFrame:
    seq: int
    mime_type: str
    width: int
    height: int
    orientation: str
    data_b64: str
    captured_at: int

    def to_event_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "mime_type": self.mime_type,
            "width": self.width,
            "height": self.height,
            "orientation": self.orientation,
            "data_b64": self.data_b64,
            "captured_at": self.captured_at,
        }


class LatestFrameSlot:
    """Single-slot latest-frame buffer protecting slow SSE consumers."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._latest: SimulatorFrame | None = None
        self._closed = False

    def publish(self, frame: SimulatorFrame) -> None:
        with self._cond:
            if self._closed:
                return
            self._latest = frame
            self._cond.notify_all()

    def take_next(self, timeout_s: float = 0.5) -> SimulatorFrame | None:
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


@dataclass
class _ActiveRecording:
    recording_id: str
    proc: subprocess.Popen[bytes]
    output_path: Path
    started_at_ms: int
    udid: str
    ledger_name: str
    duration_timer: threading.Timer | None = None
    stopping: bool = False
    stop_done: threading.Event = field(default_factory=threading.Event)


@dataclass
class _SessionRecord:
    session_id: str
    session_title: str | None = None
    pane_state: str = "loading"
    device_udid: str | None = None
    device_name: str | None = None
    os_version: str | None = None
    device_family: str = "iphone"
    screen_width: int = 1206
    screen_height: int = 2622
    orientation: str = "portrait"
    appearance: str = "light"
    recording_started_at: int | None = None
    busy_owner: dict[str, Any] | None = None
    error_code: str | None = None
    updated_at: int = field(default_factory=lambda: int(time.time()))
    last_activity_at: float = field(default_factory=time.monotonic)
    active_recording: _ActiveRecording | None = None
    starting_recording: bool = False
    frame_seq: int = 0
    last_frame_digest: str | None = None
    last_frame: SimulatorFrame | None = None
    capture_failures: int = 0
    capture_stop: threading.Event | None = None
    capture_thread: threading.Thread | None = None


class SimulatorSessionManager:
    """Coordinate simulator sessions, exclusivity locks, SSE streaming, and lifecycle."""

    def __init__(
        self,
        *,
        backend: SimulatorBackendPort,
        input_driver: SimulatorInputDriver,
        takeover: TakeoverStateMachine,
        ledger: SimulatorProcessLedger,
        data_root: Path,
        frame_fps: int = DEFAULT_FRAME_FPS,
        idle_timeout_s: int = DEFAULT_IDLE_TIMEOUT_S,
        stream_format: str = "jpeg",
        max_recording_duration_s: float = DEFAULT_MAX_RECORDING_DURATION_S,
        max_recordings_total_bytes: int = DEFAULT_MAX_RECORDINGS_TOTAL_BYTES,
    ) -> None:
        self._backend = backend
        self._input_driver = input_driver
        self._takeover = takeover
        self._ledger = ledger
        self._data_root = Path(data_root).resolve()
        self._recordings_dir = self._data_root / "recordings"
        self._frame_fps = max(1, min(10, int(frame_fps)))
        self._idle_timeout_s = max(30, min(3600, int(idle_timeout_s)))
        self._stream_format = "png" if stream_format == "png" else "jpeg"
        self._max_recording_duration_s = max(0.05, float(max_recording_duration_s))
        self._max_recordings_total_bytes = max(0, int(max_recordings_total_bytes))
        self._lock = threading.RLock()
        self._sessions: dict[str, _SessionRecord] = {}
        self._device_owners: dict[str, str] = {}
        self._subscribers: dict[str, dict[int, tuple[LatestFrameSlot, list[dict[str, Any]]]]] = {}
        self._next_sub_id = 1
        self._shutdown = threading.Event()

    def apply_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        applied: dict[str, Any] = {}
        with self._lock:
            fps = settings.get("frame_fps")
            if isinstance(fps, int) and not isinstance(fps, bool) and 1 <= fps <= 10:
                self._frame_fps = fps
                applied["frame_fps"] = fps
            idle_s = settings.get("idle_timeout_s")
            if isinstance(idle_s, int) and not isinstance(idle_s, bool) and 30 <= idle_s <= 3600:
                self._idle_timeout_s = idle_s
                applied["idle_timeout_s"] = idle_s
        return applied

    def health_payload(self) -> dict[str, Any]:
        runtime = self._backend.probe_runtime()
        with self._lock:
            active_sessions = len([s for s in self._sessions.values() if s.device_udid is not None])
        sim_state = runtime.get("state")
        if sim_state == "ok":
            health_state = "ready" if active_sessions > 0 else "idle"
        else:
            health_state = "degraded"
        return {
            "state": health_state,
            "platform": runtime.get("platform_name") or sys.platform,
            "xcode_available": bool(runtime.get("xcode_available")),
            "simctl_path": runtime.get("simctl_path"),
            "active_sessions": active_sessions,
            "booted_managed_devices": self._ledger.list_booted_devices(),
            "mcp_uds_ready": True,
        }

    def runtime_status(self) -> dict[str, Any]:
        status = self._backend.probe_runtime()
        return {
            "state": status["state"],
            "platform_supported": bool(status["platform_supported"]),
            "xcode_available": bool(status["xcode_available"]),
            "simctl_available": bool(status["simctl_available"]),
            "device_count": int(status["device_count"]),
            "error_code": status.get("error_code"),
            "message": str(status.get("message") or ""),
        }

    def list_devices(self, *, refresh: bool = False) -> dict[str, Any]:
        runtime = self._backend.probe_runtime()
        if runtime["state"] in ("noxcode", "fail"):
            return {
                "status": runtime["state"],
                "devices": [],
                "error_code": runtime.get("error_code"),
            }
        try:
            raw_devices = self._backend.list_devices(refresh=refresh)
        except SimulatorError as exc:
            return {
                "status": "fail",
                "devices": [],
                "error_code": exc.code,
            }
        with self._lock:
            enriched: list[dict[str, Any]] = []
            for item in raw_devices:
                udid = item["udid"]
                owner_sid = self._device_owners.get(udid)
                owner_title = None
                if owner_sid is not None and owner_sid in self._sessions:
                    owner_title = self._sessions[owner_sid].session_title
                enriched.append(
                    {
                        "udid": udid,
                        "name": item["name"],
                        "runtime": item["runtime"],
                        "os_version": item["os_version"],
                        "state": item["state"],
                        "is_available": bool(item["is_available"]),
                        "device_family": item["device_family"],
                        "screen_width": int(item["screen_width"]),
                        "screen_height": int(item["screen_height"]),
                        "owner_session_id": owner_sid,
                        "owner_session_title": owner_title,
                    }
                )
        status = "ok" if enriched else "nosim"
        return {
            "status": status,
            "devices": enriched,
            "error_code": None if enriched else "ios_simulator.no_devices",
        }

    def _get_or_create_locked(
        self,
        session_id: str,
        *,
        initial_runtime: dict[str, Any] | None = None,
    ) -> _SessionRecord:
        rec = self._sessions.get(session_id)
        if rec is None:
            rec = _SessionRecord(session_id=session_id)
            if initial_runtime is not None and initial_runtime.get("state") in ("noxcode", "nosim", "fail"):
                rec.pane_state = str(initial_runtime["state"])
                rec.error_code = initial_runtime.get("error_code")
            self._sessions[session_id] = rec
        return rec

    def _ensure_session_initialized(self, session_id: str) -> None:
        """Probe simulator runtime outside self._lock before initializing a new session record."""
        with self._lock:
            if session_id in self._sessions:
                return
        runtime = self._backend.probe_runtime()
        with self._lock:
            self._get_or_create_locked(session_id, initial_runtime=runtime)

    def _snapshot_locked(self, rec: _SessionRecord) -> dict[str, Any]:
        ctrl = self._takeover.snapshot_state(rec.session_id)
        stream_connected = bool(self._subscribers.get(rec.session_id))
        return {
            "session_id": rec.session_id,
            "pane_state": rec.pane_state,
            "device_udid": rec.device_udid,
            "device_name": rec.device_name,
            "os_version": rec.os_version,
            "device_family": rec.device_family,
            "screen_width": rec.screen_width,
            "screen_height": rec.screen_height,
            "orientation": rec.orientation,
            "appearance": rec.appearance,
            "recording": rec.active_recording is not None,
            "recording_started_at": rec.recording_started_at,
            "control_state": ctrl["control_state"],
            "control_reason": ctrl["control_reason"],
            "agent_action": ctrl["agent_action"],
            "busy_owner": dict(rec.busy_owner) if rec.busy_owner else None,
            "stream_connected": stream_connected,
            "error_code": rec.error_code,
            "updated_at": rec.updated_at,
        }

    def get_session_state(self, session_id: str) -> dict[str, Any]:
        self._ensure_session_initialized(session_id)
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            return self._snapshot_locked(rec)

    def publish_session_state(self, session_id: str) -> dict[str, Any]:
        self._ensure_session_initialized(session_id)
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            rec.updated_at = int(time.time())
            snap = self._snapshot_locked(rec)
            subs = list(self._subscribers.get(session_id, {}).values())
            for slot, queue in subs:
                queue.append(dict(snap))
                if len(queue) > _MAX_SSE_QUEUE:
                    del queue[:-_MAX_SSE_QUEUE]
        for slot, _queue in subs:
            slot.wake()
        return snap

    def _find_device(self, udid: str, *, refresh: bool = True) -> dict[str, Any] | None:
        devices = self._backend.list_devices(refresh=refresh)
        for item in devices:
            if item["udid"] == udid:
                return item
        return None

    def _release_device_locked(self, rec: _SessionRecord) -> None:
        old_udid = rec.device_udid
        if old_udid and self._device_owners.get(old_udid) == rec.session_id:
            self._device_owners.pop(old_udid, None)
        rec.device_udid = None
        rec.device_name = None
        rec.os_version = None
        rec.busy_owner = None
        rec.last_frame_digest = None
        rec.capture_failures = 0

    def _acquire_device_locked(self, rec: _SessionRecord, udid: str, session_title: str | None) -> None:
        if session_title is not None and session_title.strip():
            rec.session_title = session_title.strip()
        owner_sid = self._device_owners.get(udid)
        if owner_sid is not None and owner_sid != rec.session_id:
            owner_rec = self._sessions.get(owner_sid)
            owner_title = owner_rec.session_title if owner_rec else None
            rec.pane_state = "busy"
            rec.busy_owner = {"session_id": owner_sid, "session_title": owner_title}
            rec.error_code = "ios_simulator.device_busy"
            rec.updated_at = int(time.time())
            subs = list(self._subscribers.get(rec.session_id, {}).values())
            snap = self._snapshot_locked(rec)
            for slot, queue in subs:
                queue.append(dict(snap))
                if len(queue) > _MAX_SSE_QUEUE:
                    del queue[:-_MAX_SSE_QUEUE]
            for slot, _queue in subs:
                slot.wake()
            raise SimulatorError(
                "ios_simulator.device_busy",
                "Simulator device is already held by another active session.",
                http_status=409,
                retryable=True,
                details={
                    "udid": udid,
                    "owner_session_id": owner_sid,
                    "owner_session_title": owner_title,
                },
            )
        if rec.device_udid and rec.device_udid != udid:
            if self._device_owners.get(rec.device_udid) == rec.session_id:
                self._device_owners.pop(rec.device_udid, None)
        self._device_owners[udid] = rec.session_id
        rec.device_udid = udid
        rec.busy_owner = None
        rec.error_code = None

    def device_operation(
        self,
        session_id: str,
        *,
        action: str,
        udid: str | None = None,
        session_title: str | None = None,
    ) -> dict[str, Any]:
        """Execute select/boot/shutdown/release/reconnect with exclusivity enforcement."""
        clean_action = action.strip().lower()
        if clean_action not in ("select", "boot", "shutdown", "release", "reconnect"):
            raise SimulatorError("request.invalid_payload", f"Unsupported device action: {action}", http_status=400)

        if clean_action == "release":
            self._stop_recording_if_active(session_id)
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                self._release_device_locked(rec)
                rec.pane_state = "loading"
                rec.error_code = None
                rec.updated_at = int(time.time())
            self._stop_capture_loop(session_id)
            return self.publish_session_state(session_id)

        if clean_action == "reconnect":
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                target = rec.device_udid
                if not target:
                    raise SimulatorError("ios_simulator.device_not_selected", "No simulator is selected for this session.", http_status=409)
            info = self._find_device(target, refresh=True)
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                rec.capture_failures = 0
                if info is None:
                    rec.pane_state = "lost"
                    rec.error_code = "ios_simulator.device_not_found"
                elif info["state"] == "Booted":
                    rec.pane_state = "ok"
                    rec.error_code = None
                else:
                    rec.pane_state = "off"
                    rec.error_code = None
                rec.updated_at = int(time.time())
            if info and info["state"] == "Booted":
                self._capture_once(session_id, force_publish=True)
                self._ensure_capture_loop(session_id)
            return self.publish_session_state(session_id)

        if clean_action == "shutdown":
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                target = (udid or rec.device_udid or "").strip()
                if not target:
                    raise SimulatorError("ios_simulator.device_not_selected", "No simulator UDID provided.", http_status=409)
                owner_sid = self._device_owners.get(target)
                if owner_sid is not None and owner_sid != session_id:
                    owner_rec = self._sessions.get(owner_sid)
                    raise SimulatorError(
                        "ios_simulator.device_busy",
                        "Simulator device is held by another session.",
                        http_status=409,
                        details={"udid": target, "owner_session_id": owner_sid, "owner_session_title": owner_rec.session_title if owner_rec else None},
                    )
            self._stop_recording_if_active(session_id)
            self._stop_capture_loop(session_id)
            self._backend.shutdown_device(target)
            self._ledger.clear_booted_device(target)
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                if rec.device_udid == target:
                    rec.pane_state = "off"
                    rec.error_code = None
                    rec.last_frame_digest = None
                    rec.updated_at = int(time.time())
            return self.publish_session_state(session_id)

        # select or boot
        target = (udid or "").strip()
        if not target:
            with self._lock:
                target = (self._get_or_create_locked(session_id).device_udid or "").strip()
        if not target:
            raise SimulatorError("request.invalid_payload", "Argument 'udid' is required.", http_status=400)

        runtime = self._backend.probe_runtime()
        if runtime["state"] in ("noxcode", "fail"):
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                rec.pane_state = runtime["state"]
                rec.error_code = runtime.get("error_code")
            self.publish_session_state(session_id)
            raise SimulatorError(
                str(runtime.get("error_code") or "ios_simulator.xcode_unavailable"),
                str(runtime.get("message") or "Simulator runtime unavailable."),
                http_status=503,
            )

        info = self._find_device(target, refresh=True)
        if info is None:
            raise SimulatorError("ios_simulator.device_not_found", f"Simulator device not found: {target}", http_status=404)

        with self._lock:
            rec = self._get_or_create_locked(session_id)
            if rec.device_udid and rec.device_udid != target:
                if rec.active_recording is not None or rec.starting_recording:
                    raise SimulatorError("ios_simulator.recording_active", "Stop active recording before switching device.", http_status=409)
            self._acquire_device_locked(rec, target, session_title)
            rec.device_name = info["name"]
            rec.os_version = info["os_version"]
            rec.device_family = info["device_family"]
            rec.screen_width = int(info["screen_width"])
            rec.screen_height = int(info["screen_height"])
            rec.last_activity_at = time.monotonic()

        if clean_action == "select":
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                rec.pane_state = "ok" if info["state"] == "Booted" else "off"
                rec.error_code = None
                rec.last_frame_digest = None
            snap = self.publish_session_state(session_id)
            if info["state"] == "Booted":
                self._capture_once(session_id, force_publish=True)
                self._ensure_capture_loop(session_id)
            else:
                self._stop_capture_loop(session_id)
            return snap

        # boot
        was_booted = info["state"] == "Booted"
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            rec.pane_state = "boot"
            rec.error_code = None
        self.publish_session_state(session_id)
        try:
            self._backend.boot_device(target)
        except SimulatorError as exc:
            should_publish = False
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                if rec.device_udid == target:
                    rec.pane_state = "fail"
                    rec.error_code = exc.code
                    should_publish = True
            if should_publish:
                self.publish_session_state(session_id)
            raise
        if not was_booted:
            self._ledger.record_booted_device(target)
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            if rec.device_udid != target:
                return self._snapshot_locked(rec)
            rec.pane_state = "ok"
            rec.error_code = None
            rec.capture_failures = 0
            rec.last_frame_digest = None
        snap = self.publish_session_state(session_id)
        self._capture_once(session_id, force_publish=True)
        self._ensure_capture_loop(session_id)
        return snap

    def _require_selected_device(self, session_id: str) -> tuple[str, str]:
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            if not rec.device_udid:
                raise SimulatorError("ios_simulator.device_not_selected", "No simulator device is selected for this session.", http_status=409)
            return rec.device_udid, rec.pane_state

    def handle_human_input(self, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Dispatch manual input after enforcing takeover barrier."""
        self._takeover.assert_human_input_allowed(session_id)
        udid, pane_state = self._require_selected_device(session_id)
        if pane_state == "off":
            raise SimulatorError("ios_simulator.device_off", "Simulator is shut down.", http_status=409)
        input_type = str(body.get("type") or "").strip().lower()
        if input_type == "tap":
            nx, ny = self._normalize_point(session_id, body)
            return self._input_driver.tap(udid, nx, ny)
        if input_type == "swipe":
            fx = self._require_norm(body.get("from_x"), "from_x")
            fy = self._require_norm(body.get("from_y"), "from_y")
            tx = self._require_norm(body.get("to_x"), "to_x")
            ty = self._require_norm(body.get("to_y"), "to_y")
            raw_duration = body.get("duration_ms", 250)
            if raw_duration is None:
                duration_ms = 250
            elif isinstance(raw_duration, bool) or not isinstance(raw_duration, int):
                raise SimulatorError("request.invalid_payload", "Argument 'duration_ms' must be an integer.", http_status=400)
            else:
                duration_ms = max(50, min(5000, raw_duration))
            return self._input_driver.swipe(udid, fx, fy, tx, ty, duration_ms)
        if input_type == "text":
            text = body.get("text")
            if not isinstance(text, str):
                raise SimulatorError("request.invalid_payload", "Argument 'text' must be a string.", http_status=400)
            submit = bool(body.get("submit", False))
            return self._input_driver.type_text(udid, text, submit=submit)
        if input_type == "key":
            key = str(body.get("key") or "").strip().lower()
            return self._input_driver.press_key(udid, key)
        raise SimulatorError("request.invalid_payload", f"Unsupported input type: {input_type}", http_status=400)

    def agent_tap(self, session_id: str, x: float, y: float) -> dict[str, Any]:
        udid, pane_state = self._require_selected_device(session_id)
        if pane_state == "off":
            raise SimulatorError("ios_simulator.device_off", "Simulator is shut down.", http_status=409)
        return self._input_driver.tap(udid, max(0.0, min(1.0, float(x))), max(0.0, min(1.0, float(y))))

    def agent_swipe(
        self,
        session_id: str,
        from_x: float,
        from_y: float,
        to_x: float,
        to_y: float,
        duration_ms: int,
    ) -> dict[str, Any]:
        udid, pane_state = self._require_selected_device(session_id)
        if pane_state == "off":
            raise SimulatorError("ios_simulator.device_off", "Simulator is shut down.", http_status=409)
        return self._input_driver.swipe(
            udid,
            max(0.0, min(1.0, float(from_x))),
            max(0.0, min(1.0, float(from_y))),
            max(0.0, min(1.0, float(to_x))),
            max(0.0, min(1.0, float(to_y))),
            max(50, min(5000, int(duration_ms))),
        )

    def agent_type(self, session_id: str, text: str, *, submit: bool = False) -> dict[str, Any]:
        udid, pane_state = self._require_selected_device(session_id)
        if pane_state == "off":
            raise SimulatorError("ios_simulator.device_off", "Simulator is shut down.", http_status=409)
        return self._input_driver.type_text(udid, text, submit=submit)

    def _require_norm(self, value: Any, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SimulatorError("request.invalid_payload", f"Argument '{name}' must be a number.", http_status=400)
        return max(0.0, min(1.0, float(value)))

    def _normalize_point(self, session_id: str, body: dict[str, Any]) -> tuple[float, float]:
        if "x" in body and "y" in body:
            return self._require_norm(body["x"], "x"), self._require_norm(body["y"], "y")
        if "pixel_x" in body and "pixel_y" in body:
            px, py = body["pixel_x"], body["pixel_y"]
            if isinstance(px, bool) or not isinstance(px, (int, float)) or isinstance(py, bool) or not isinstance(py, (int, float)):
                raise SimulatorError("request.invalid_payload", "pixel_x and pixel_y must be numbers.", http_status=400)
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                w = max(1, rec.screen_width)
                h = max(1, rec.screen_height)
            return max(0.0, min(1.0, float(px) / w)), max(0.0, min(1.0, float(py) / h))
        raise SimulatorError("request.invalid_payload", "Provide normalized (x, y) or (pixel_x, pixel_y).", http_status=400)

    def handle_device_action(
        self,
        session_id: str,
        body: dict[str, Any],
        *,
        from_agent: bool = False,
    ) -> dict[str, Any]:
        """Execute home/lock/rotate/appearance (plus open_url/launch_app/terminate_app for Agent)."""
        if not from_agent:
            self._takeover.assert_human_input_allowed(session_id)
        udid, pane_state = self._require_selected_device(session_id)
        if pane_state == "off":
            raise SimulatorError("ios_simulator.device_off", "Simulator is shut down.", http_status=409)
        action = str(body.get("action") or "").strip().lower()
        if action == "appearance":
            appearance = str(body.get("appearance") or "").strip().lower()
            self._backend.set_appearance(udid, appearance)
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                rec.appearance = appearance
            snap = self.publish_session_state(session_id)
            self._capture_once(session_id, force_publish=True)
            return {"ok": True, "action": action, "appearance": appearance, "state": snap}
        if action == "rotate":
            requested = body.get("orientation")
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                if isinstance(requested, str) and requested.strip().lower() in ("portrait", "landscape"):
                    next_orient = requested.strip().lower()
                else:
                    next_orient = "landscape" if rec.orientation == "portrait" else "portrait"
                if next_orient != rec.orientation:
                    rec.orientation = next_orient
                    rec.screen_width, rec.screen_height = rec.screen_height, rec.screen_width
            snap = self.publish_session_state(session_id)
            return {"ok": True, "action": action, "orientation": snap["orientation"], "state": snap}
        if action in ("home", "lock"):
            res = self._input_driver.press_key(udid, action)
            return {"ok": True, "action": action, "result": res, "state": self.get_session_state(session_id)}
        if from_agent and action == "open_url":
            url = validate_open_url(str(body.get("url") or ""))
            self._backend.open_url(udid, url)
            return {"ok": True, "action": action, "url": url}
        if from_agent and action == "launch_app":
            bundle_id = validate_bundle_id(str(body.get("bundle_id") or ""))
            return self._backend.launch_app(udid, bundle_id)
        if from_agent and action == "terminate_app":
            bundle_id = validate_bundle_id(str(body.get("bundle_id") or ""))
            self._backend.terminate_app(udid, bundle_id)
            return {"ok": True, "action": action, "bundle_id": bundle_id}
        raise SimulatorError("request.invalid_payload", f"Unsupported device action: {action}", http_status=400)

    def capture_screenshot(
        self,
        session_id: str,
        *,
        annotations: list[Any] | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        udid, pane_state = self._require_selected_device(session_id)
        if pane_state == "off":
            raise SimulatorError("ios_simulator.device_off", "Simulator is shut down.", http_status=409)
        raw_png = self._backend.screenshot(udid, fmt="png")
        clamped_png, width, height = clamp_png_max_edge(raw_png, max_edge=MAX_SCREENSHOT_EDGE_PX)
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            rec.screen_width = width
            rec.screen_height = height
        filename = f"ios-sim-{udid[:8]}-{int(time.time())}.png"
        return {
            "ok": True,
            "mime_type": "image/png",
            "width": width,
            "height": height,
            "data_b64": base64.b64encode(clamped_png).decode("ascii"),
            "filename": filename,
            "annotations": list(annotations or []),
            "note": note,
        }

    def reconcile_recordings_quota(self, *, protect_paths: set[Path] | None = None) -> dict[str, int]:
        """Evict oldest completed recordings when total size exceeds the configured quota."""
        rec_dir = self._recordings_dir
        if not rec_dir.exists() or rec_dir.is_symlink() or not rec_dir.is_dir():
            return {"removed_files": 0, "reclaimed_bytes": 0, "remaining_bytes": 0}
        protected = {p.resolve() for p in (protect_paths or set())}
        with self._lock:
            for rec in self._sessions.values():
                if rec.active_recording is not None:
                    protected.add(rec.active_recording.output_path.resolve())
        entries: list[tuple[float, int, Path]] = []
        total_bytes = 0
        try:
            children = list(rec_dir.iterdir())
        except OSError:
            return {"removed_files": 0, "reclaimed_bytes": 0, "remaining_bytes": 0}
        for child in children:
            if child.is_symlink() or not child.is_file() or child.suffix.lower() != ".mp4":
                continue
            try:
                st = child.stat()
            except OSError:
                continue
            total_bytes += st.st_size
            entries.append((st.st_mtime, st.st_size, child.resolve()))
        removed = 0
        reclaimed = 0
        if total_bytes > self._max_recordings_total_bytes:
            entries.sort(key=lambda item: item[0])
            for _mtime, size_bytes, path in entries:
                if total_bytes <= self._max_recordings_total_bytes:
                    break
                if path in protected:
                    continue
                try:
                    path.unlink(missing_ok=True)
                    removed += 1
                    reclaimed += size_bytes
                    total_bytes = max(0, total_bytes - size_bytes)
                except OSError:
                    continue
        return {
            "removed_files": removed,
            "reclaimed_bytes": reclaimed,
            "remaining_bytes": total_bytes,
        }

    def _finalize_recording_stop(self, session_id: str, active: _ActiveRecording) -> None:
        # Keep active_recording visible until the process stops and the ledger entry is cleared.
        try:
            self._backend.stop_recording(active.proc)
        finally:
            try:
                self._ledger.clear_recording_process(pid=active.proc.pid, name=active.ledger_name)
            finally:
                with self._lock:
                    rec = self._sessions.get(session_id)
                    if rec is not None and rec.active_recording is active:
                        rec.active_recording = None
                        rec.recording_started_at = None
                active.stop_done.set()

    def _enforce_recording_duration_limit(self, session_id: str, recording_id: str) -> None:
        with self._lock:
            rec = self._sessions.get(session_id)
            if (
                rec is None
                or rec.active_recording is None
                or rec.active_recording.recording_id != recording_id
                or rec.active_recording.stopping
            ):
                return
            active = rec.active_recording
            active.stopping = True
        self._finalize_recording_stop(session_id, active)
        self.reconcile_recordings_quota(protect_paths={active.output_path})
        self.publish_session_state(session_id)

    def start_recording(self, session_id: str) -> dict[str, Any]:
        udid, pane_state = self._require_selected_device(session_id)
        if pane_state == "off":
            raise SimulatorError("ios_simulator.device_off", "Simulator is shut down.", http_status=409)
        self.reconcile_recordings_quota()
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            if rec.active_recording is not None or rec.starting_recording:
                raise SimulatorError("ios_simulator.recording_active", "Recording is already active.", http_status=409)
            rec.starting_recording = True
            recording_id = uuid.uuid4().hex[:12]
            output_path = self._recordings_dir / f"ios-sim-{udid[:8]}-{recording_id}.mp4"
        proc: subprocess.Popen[bytes] | None = None
        ledger_name = f"recording-{session_id}-{recording_id}"
        duration_timer: threading.Timer | None = None
        try:
            self._recordings_dir.mkdir(parents=True, exist_ok=True)
            proc, argv = self._backend.start_recording(udid, output_path)
            started_at_ms = int(time.time() * 1000)
            self._ledger.record_recording_process(
                proc.pid,
                argv,
                session_id=session_id,
                udid=udid,
                output_path=str(output_path),
                name=ledger_name,
            )
            cancelled = False
            with self._lock:
                rec = self._get_or_create_locked(session_id)
                if self._shutdown.is_set() or rec.device_udid != udid:
                    rec.starting_recording = False
                    cancelled = True
                else:
                    duration_timer = threading.Timer(
                        self._max_recording_duration_s,
                        self._enforce_recording_duration_limit,
                        args=(session_id, recording_id),
                    )
                    duration_timer.daemon = True
                    rec.active_recording = _ActiveRecording(
                        recording_id=recording_id,
                        proc=proc,
                        output_path=output_path,
                        started_at_ms=started_at_ms,
                        udid=udid,
                        ledger_name=ledger_name,
                        duration_timer=duration_timer,
                    )
                    rec.recording_started_at = started_at_ms
                    rec.starting_recording = False
            if cancelled:
                raise SimulatorError(
                    "ios_simulator.device_not_selected",
                    "Simulator session changed while starting recording.",
                    http_status=409,
                )
            if duration_timer is not None:
                duration_timer.start()
            proc = None
        except BaseException:
            if duration_timer is not None:
                duration_timer.cancel()
            with self._lock:
                rec = self._sessions.get(session_id)
                if rec is not None and rec.starting_recording:
                    rec.starting_recording = False
            if proc is not None:
                try:
                    self._backend.stop_recording(proc)
                finally:
                    self._ledger.clear_recording_process(pid=proc.pid, name=ledger_name)
            raise
        snap = self.publish_session_state(session_id)
        return {
            "ok": True,
            "recording": True,
            "recording_id": recording_id,
            "started_at": started_at_ms,
            "max_duration_s": self._max_recording_duration_s,
            "state": snap,
        }

    def stop_recording(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            active = rec.active_recording
            if active is None or active.stopping:
                raise SimulatorError("ios_simulator.recording_not_active", "No active recording to stop.", http_status=409)
            active.stopping = True
        if active.duration_timer is not None:
            active.duration_timer.cancel()
        self._finalize_recording_stop(session_id, active)
        duration_ms = max(0, int(time.time() * 1000) - active.started_at_ms)
        size_bytes = active.output_path.stat().st_size if active.output_path.exists() else 0
        data_b64: str | None = None
        if 0 < size_bytes <= MAX_ATTACH_RECORDING_BYTES and active.output_path.is_file():
            try:
                data_b64 = base64.b64encode(active.output_path.read_bytes()).decode("ascii")
            except OSError:
                data_b64 = None
        self.reconcile_recordings_quota(protect_paths={active.output_path})
        self.publish_session_state(session_id)
        return {
            "ok": True,
            "recording": False,
            "recording_id": active.recording_id,
            "mime_type": "video/mp4",
            "path": str(active.output_path),
            "filename": active.output_path.name,
            "size_bytes": int(size_bytes),
            "duration_ms": duration_ms,
            "data_b64": data_b64,
        }

    def _stop_recording_if_active(self, session_id: str) -> None:
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is None or rec.active_recording is None:
                return
            active = rec.active_recording
            if active.stopping:
                wait_only = True
            else:
                active.stopping = True
                wait_only = False
        if wait_only:
            active.stop_done.wait(timeout=5.0)
            return
        if active.duration_timer is not None:
            active.duration_timer.cancel()
        self._finalize_recording_stop(session_id, active)
        self.reconcile_recordings_quota()

    def read_logs(
        self,
        session_id: str,
        *,
        last: str | None = None,
        limit: int | str | None = None,
        predicate: str | None = None,
    ) -> dict[str, Any]:
        udid, pane_state = self._require_selected_device(session_id)
        if pane_state == "off":
            raise SimulatorError("ios_simulator.device_off", "Simulator is shut down.", http_status=409)
        clean_last, clean_limit, clean_pred = validate_log_query(last=last, limit=limit, predicate=predicate)
        return self._backend.read_logs(udid, last=clean_last, limit=clean_limit, predicate=clean_pred)

    def subscribe_stream(self, session_id: str) -> tuple[int, LatestFrameSlot, list[dict[str, Any]]]:
        self._ensure_session_initialized(session_id)
        slot = LatestFrameSlot()
        queue: list[dict[str, Any]] = []
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            sub_id = self._next_sub_id
            self._next_sub_id += 1
            self._subscribers.setdefault(session_id, {})[sub_id] = (slot, queue)
            should_start = rec.device_udid is not None and rec.pane_state in ("ok", "lost")
            last_frame = rec.last_frame
            snap = self._snapshot_locked(rec)
        queue.append(snap)
        if last_frame is not None:
            slot.publish(last_frame)
        if should_start:
            self._ensure_capture_loop(session_id)
        return sub_id, slot, queue

    def unsubscribe_stream(self, session_id: str, sub_id: int) -> None:
        with self._lock:
            bucket = self._subscribers.get(session_id)
            entry = bucket.pop(sub_id, None) if bucket else None
            if bucket is not None and not bucket:
                self._subscribers.pop(session_id, None)
                no_more = True
            else:
                no_more = False
        if entry is not None:
            entry[0].close()
        if no_more:
            self._stop_capture_loop(session_id)

    def drain_state_events(self, session_id: str, sub_id: int) -> list[dict[str, Any]]:
        with self._lock:
            entry = self._subscribers.get(session_id, {}).get(sub_id)
            if entry is None or not entry[1]:
                return []
            items = list(entry[1])
            entry[1].clear()
            return items

    def _capture_once(self, session_id: str, *, force_publish: bool = False) -> bool:
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is None or not rec.device_udid or rec.pane_state not in ("ok", "lost"):
                return False
            udid = rec.device_udid
            orientation = rec.orientation
            prev_state = rec.pane_state
        try:
            raw = self._backend.screenshot(udid, fmt=self._stream_format, timeout_s=8.0)
            clamped, width, height, mime_type = clamp_image_max_edge(
                raw,
                "image/jpeg" if self._stream_format == "jpeg" else "image/png",
                max_edge=MAX_SCREENSHOT_EDGE_PX,
            )
        except SimulatorError as exc:
            should_publish = False
            with self._lock:
                rec = self._sessions.get(session_id)
                if rec is None or rec.device_udid != udid:
                    return False
                rec.capture_failures += 1
                if rec.capture_failures >= _LOST_FAILURE_THRESHOLD and rec.pane_state != "lost":
                    rec.pane_state = "lost"
                    rec.error_code = exc.code
                    should_publish = True
            if should_publish:
                self.publish_session_state(session_id)
            return False

        digest = hashlib.sha256(clamped).hexdigest()
        recovered = False
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is None or rec.device_udid != udid:
                return False
            rec.capture_failures = 0
            rec.screen_width = width
            rec.screen_height = height
            if prev_state == "lost" and rec.pane_state == "lost":
                rec.pane_state = "ok"
                rec.error_code = None
                recovered = True
            if not force_publish and digest == rec.last_frame_digest:
                if recovered:
                    pass
                else:
                    return True
            rec.last_frame_digest = digest
            rec.frame_seq += 1
            frame = SimulatorFrame(
                seq=rec.frame_seq,
                mime_type=mime_type,
                width=width,
                height=height,
                orientation=orientation,
                data_b64=base64.b64encode(clamped).decode("ascii"),
                captured_at=int(time.time()),
            )
            rec.last_frame = frame
            subs = list(self._subscribers.get(session_id, {}).values())
        if recovered:
            self.publish_session_state(session_id)
        for slot, _queue in subs:
            slot.publish(frame)
        return True

    def _ensure_capture_loop(self, session_id: str) -> None:
        with self._lock:
            rec = self._get_or_create_locked(session_id)
            if rec.capture_thread is not None and rec.capture_thread.is_alive():
                return
            stop_ev = threading.Event()
            rec.capture_stop = stop_ev

            def _loop() -> None:
                backoff_s = 0.0
                while not self._shutdown.is_set() and not stop_ev.is_set():
                    with self._lock:
                        has_subs = bool(self._subscribers.get(session_id))
                        active_rec = self._sessions.get(session_id)
                        fps = self._frame_fps
                        valid = active_rec is not None and active_rec.device_udid is not None and active_rec.pane_state in ("ok", "lost")
                    if not has_subs or not valid:
                        return
                    ok = self._capture_once(session_id, force_publish=False)
                    if ok:
                        backoff_s = 0.0
                        wait_s = 1.0 / float(max(1, fps))
                    else:
                        backoff_s = min(_MAX_BACKOFF_S, max(0.5, backoff_s * 2.0 if backoff_s else 0.5))
                        wait_s = backoff_s
                    stop_ev.wait(timeout=wait_s)

            thread = threading.Thread(target=_loop, name=f"ios-sim-capture-{session_id[:16]}", daemon=True)
            rec.capture_thread = thread
            thread.start()

    def _stop_capture_loop(self, session_id: str) -> None:
        with self._lock:
            rec = self._sessions.get(session_id)
            if rec is None:
                return
            stop_ev = rec.capture_stop
            thread = rec.capture_thread
            rec.capture_stop = None
            rec.capture_thread = None
        if stop_ev is not None:
            stop_ev.set()
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def shutdown_all(self, *, shutdown_managed_devices: bool = True) -> None:
        """Stop all streams, recordings, and optionally shut down plugin-booted devices."""
        self._shutdown.set()
        with self._lock:
            session_ids = list(self._sessions.keys())
            sub_entries = [entry for bucket in self._subscribers.values() for entry in bucket.values()]
            self._subscribers.clear()
        for slot, _queue in sub_entries:
            slot.close()
        for sid in session_ids:
            self._stop_capture_loop(sid)
            self._stop_recording_if_active(sid)
        self._ledger.cleanup_stale_recordings()
        if shutdown_managed_devices:
            for udid in list(self._ledger.list_booted_devices()):
                try:
                    self._backend.shutdown_device(udid)
                except SimulatorError:
                    pass
                finally:
                    self._ledger.clear_booted_device(udid)
