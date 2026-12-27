"""Deterministic fake simulator backend and input driver for unit tests."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import threading
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.errors import SimulatorError
from backend.image_utils import encode_solid_png
from backend.simctl_driver import parse_os_version, validate_log_query

UDID_A = "11111111-1111-4111-8111-111111111111"
UDID_B = "22222222-2222-4222-8222-222222222222"
UDID_IPAD = "33333333-3333-4333-8333-333333333333"


class FakeSimulatorBackend:
    """In-memory SimulatorBackendPort covering all runtime and failure modes."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.runtime_mode = "ok"
        self.devices: dict[str, dict[str, Any]] = {
            UDID_A: {
                "udid": UDID_A,
                "name": "iPhone 17",
                "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-27-3",
                "os_version": parse_os_version("com.apple.CoreSimulator.SimRuntime.iOS-27-3", "iPhone 17"),
                "state": "Shutdown",
                "is_available": True,
                "device_family": "iphone",
                "screen_width": 1206,
                "screen_height": 2622,
            },
            UDID_B: {
                "udid": UDID_B,
                "name": "iPhone 18 Pro",
                "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-27-3",
                "os_version": parse_os_version("com.apple.CoreSimulator.SimRuntime.iOS-27-3", "iPhone 18 Pro"),
                "state": "Shutdown",
                "is_available": True,
                "device_family": "iphone",
                "screen_width": 1206,
                "screen_height": 2622,
            },
            UDID_IPAD: {
                "udid": UDID_IPAD,
                "name": "iPad Pro 13-inch (M5)",
                "runtime": "com.apple.CoreSimulator.SimRuntime.iOS-27-3",
                "os_version": parse_os_version("com.apple.CoreSimulator.SimRuntime.iOS-27-3", "iPad Pro 13-inch (M5)"),
                "state": "Shutdown",
                "is_available": True,
                "device_family": "ipad",
                "screen_width": 2064,
                "screen_height": 2752,
            },
        }
        self.fail_boot = False
        self.fail_screenshots_left = 0
        self.screenshot_size = (2400, 1200)
        self.screenshot_color = (30, 60, 120, 255)
        self.screenshot_delay_s = 0.0
        self.appearances: dict[str, str] = {}
        self.opened_urls: list[tuple[str, str]] = []
        self.launched_apps: list[tuple[str, str]] = []
        self.terminated_apps: list[tuple[str, str]] = []
        self.clipboard: dict[str, str] = {}
        self.recording_stopped = 0
        self.shutdown_calls: list[str] = []

    def probe_runtime(self) -> dict[str, Any]:
        with self.lock:
            if self.runtime_mode == "noxcode":
                return {
                    "state": "noxcode",
                    "platform_supported": True,
                    "xcode_available": False,
                    "simctl_available": False,
                    "simctl_path": None,
                    "device_count": 0,
                    "error_code": "ios_simulator.xcode_unavailable",
                    "message": "xcrun missing",
                }
            if self.runtime_mode == "nosim":
                return {
                    "state": "nosim",
                    "platform_supported": True,
                    "xcode_available": True,
                    "simctl_available": True,
                    "simctl_path": "/usr/bin/xcrun",
                    "device_count": 0,
                    "error_code": "ios_simulator.no_devices",
                    "message": "No devices",
                }
            if self.runtime_mode == "fail":
                return {
                    "state": "fail",
                    "platform_supported": True,
                    "xcode_available": True,
                    "simctl_available": False,
                    "simctl_path": "/usr/bin/xcrun",
                    "device_count": 0,
                    "error_code": "ios_simulator.simctl_failed",
                    "message": "simctl crashed",
                }
            return {
                "state": "ok",
                "platform_supported": True,
                "xcode_available": True,
                "simctl_available": True,
                "simctl_path": "/usr/bin/xcrun",
                "device_count": len(self.devices),
                "error_code": None,
                "message": "Ready",
            }

    def list_devices(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        del refresh
        with self.lock:
            if self.runtime_mode == "nosim":
                return []
            if self.runtime_mode in ("noxcode", "fail"):
                raise SimulatorError("ios_simulator.simctl_failed", "Unavailable", http_status=503)
            return [dict(item) for item in self.devices.values()]

    def boot_device(self, udid: str, *, timeout_s: float = 120.0) -> None:
        del timeout_s
        with self.lock:
            if self.fail_boot:
                raise SimulatorError("ios_simulator.simctl_failed", "Boot failed", http_status=502)
            self.devices[udid]["state"] = "Booted"

    def shutdown_device(self, udid: str, *, timeout_s: float = 30.0) -> None:
        del timeout_s
        with self.lock:
            self.shutdown_calls.append(udid)
            if udid in self.devices:
                self.devices[udid]["state"] = "Shutdown"

    def screenshot(self, udid: str, *, fmt: str = "png", timeout_s: float = 15.0) -> bytes:
        del udid, fmt, timeout_s
        if self.screenshot_delay_s > 0:
            time.sleep(self.screenshot_delay_s)
        with self.lock:
            if self.fail_screenshots_left > 0:
                self.fail_screenshots_left -= 1
                raise SimulatorError("ios_simulator.simctl_failed", "Capture failed", http_status=502)
            w, h = self.screenshot_size
            rgba = self.screenshot_color
        return encode_solid_png(w, h, rgba=rgba)

    def start_recording(self, udid: str, output_path: Path) -> tuple[subprocess.Popen[bytes], list[str]]:
        del udid
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_bytes(b"\x00\x00\x00\x18ftypmp42")
        argv = [sys.executable, "-c", "import time; time.sleep(60)"]
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            shell=False,
            start_new_session=True,
        )
        return proc, argv

    def stop_recording(self, proc: subprocess.Popen[bytes], *, timeout_s: float = 10.0) -> None:
        del timeout_s
        self.recording_stopped += 1
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2.0)

    def set_appearance(self, udid: str, appearance: str) -> None:
        if appearance not in ("light", "dark"):
            raise SimulatorError("request.invalid_payload", "Bad appearance", http_status=400)
        with self.lock:
            self.appearances[udid] = appearance
            self.screenshot_color = (10, 10, 10, 255) if appearance == "dark" else (240, 240, 240, 255)

    def open_url(self, udid: str, url: str) -> None:
        with self.lock:
            self.opened_urls.append((udid, url))

    def launch_app(self, udid: str, bundle_id: str) -> dict[str, Any]:
        with self.lock:
            self.launched_apps.append((udid, bundle_id))
        return {"ok": True, "udid": udid, "bundle_id": bundle_id}

    def terminate_app(self, udid: str, bundle_id: str) -> None:
        with self.lock:
            self.terminated_apps.append((udid, bundle_id))

    def pbcopy(self, udid: str, text: str) -> None:
        with self.lock:
            self.clipboard[udid] = text

    def read_logs(
        self,
        udid: str,
        *,
        last: str = "30s",
        limit: int = 100,
        predicate: str | None = None,
        timeout_s: float = 15.0,
    ) -> dict[str, Any]:
        del timeout_s
        clean_last, clean_limit, clean_pred = validate_log_query(last=last, limit=limit, predicate=predicate)
        lines = [f"2026-12-27 12:00:0{i} Info fake-app[{i}]: event {i}" for i in range(5)]
        return {
            "ok": True,
            "udid": udid,
            "last": clean_last,
            "limit": clean_limit,
            "predicate": clean_pred,
            "count": min(len(lines), clean_limit),
            "truncated": False,
            "lines": lines[-clean_limit:],
        }


class FakeInputDriver:
    """In-memory SimulatorInputDriver recording all dispatched events."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def tap(self, udid: str, x_norm: float, y_norm: float) -> dict[str, Any]:
        payload = {"ok": True, "udid": udid, "x": x_norm, "y": y_norm}
        self.events.append(("tap", payload))
        return payload

    def swipe(
        self,
        udid: str,
        from_x: float,
        from_y: float,
        to_x: float,
        to_y: float,
        duration_ms: int,
    ) -> dict[str, Any]:
        payload = {
            "ok": True,
            "udid": udid,
            "from": [from_x, from_y],
            "to": [to_x, to_y],
            "duration_ms": duration_ms,
        }
        self.events.append(("swipe", payload))
        return payload

    def type_text(self, udid: str, text: str, *, submit: bool = False) -> dict[str, Any]:
        payload = {"ok": True, "udid": udid, "text": text, "submit": submit}
        self.events.append(("text", payload))
        return payload

    def press_key(self, udid: str, key: str) -> dict[str, Any]:
        payload = {"ok": True, "udid": udid, "key": key}
        self.events.append(("key", payload))
        return payload
