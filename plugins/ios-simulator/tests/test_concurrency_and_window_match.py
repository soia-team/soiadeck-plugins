"""Concurrency, counted barrier, udid window matching, and SOIADECK_PLUGIN_* env tests."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import threading
import time
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.errors import SimulatorError
from backend.mcp_token_uds import pop_bridge_token
from backend.simctl_driver import MacosSimulatorInputDriver, select_simulator_window_index
from backend.takeover_notifications import TakeoverNotificationBridge
from backend.takeover_state import TakeoverStateMachine


class _FakeWindowBackend:
    def __init__(self, devices: list[dict]) -> None:
        self._devices = devices
        self.copied: list[tuple[str, str]] = []

    def list_devices(self, *, refresh: bool = False) -> list[dict]:
        del refresh
        return list(self._devices)

    def pbcopy(self, udid: str, text: str) -> None:
        self.copied.append((udid, text))


class _ScriptedInputDriver(MacosSimulatorInputDriver):
    def __init__(self, backend, stdout: str) -> None:
        super().__init__(backend)
        self._stdout = stdout
        self.scripts: list[str] = []

    def _run_osascript(self, script: str, *, timeout_s: float = 5.0) -> tuple[int, str, str]:
        del timeout_s
        self.scripts.append(script)
        if "count of windows" in script:
            return 0, self._stdout, ""
        return 0, "", ""


class TestIosSimConcurrencyAndWindowMatch(unittest.TestCase):
    def test_select_simulator_window_index_strict_matching(self) -> None:
        titles = [
            "iPhone 16 — iOS 18.2",
            "iPhone 16 Pro — iOS 18.4",
            "iPad Pro — iPadOS 18.4",
        ]
        self.assertEqual(
            select_simulator_window_index(
                titles, udid="AAA", device_name="iPhone 16 Pro", os_version="iOS 18.4"
            ),
            2,
        )
        self.assertEqual(
            select_simulator_window_index(
                ["Device A (11111111-2222-3333-4444-555555555555)", "Device B"],
                udid="11111111-2222-3333-4444-555555555555",
            ),
            1,
        )
        with self.assertRaisesRegex(ValueError, "simulator_window_missing"):
            select_simulator_window_index(
                titles, udid="ZZZ", device_name="iPhone 15", os_version="iOS 17.5"
            )
        with self.assertRaisesRegex(ValueError, "simulator_window_ambiguous"):
            select_simulator_window_index(
                ["iPhone 16 — iOS 18.2", "iPhone 16 — iOS 18.4"],
                udid="DUP",
                device_name="iPhone 16",
                os_version=None,
            )

    def test_input_driver_targets_matching_window_not_window_one(self) -> None:
        backend = _FakeWindowBackend(
            [
                {"udid": "U-1", "name": "iPhone 16", "os_version": "iOS 18.2"},
                {"udid": "U-2", "name": "iPhone 16 Pro", "os_version": "iOS 18.4"},
            ]
        )
        rows = "\n".join(
            [
                "1\t0\t0\t400\t800\tiPhone 16 — iOS 18.2",
                "2\t500\t100\t400\t800\tiPhone 16 Pro — iOS 18.4",
            ]
        )
        driver = _ScriptedInputDriver(backend, rows)
        res = driver.tap("U-2", 0.5, 0.5)
        self.assertEqual(res["window_index"], 2)
        self.assertEqual((res["x"], res["y"]), (700, 500))
        self.assertIn("window 2", driver.scripts[-1])

        with self.assertRaises(SimulatorError) as ctx:
            driver.tap("U-MISSING", 0.5, 0.5)
        self.assertEqual(ctx.exception.code, "ios_simulator.input_unavailable")
        self.assertEqual(ctx.exception.details["reason"], "simulator_window_missing")

    def test_await_human_handback_counted_barrier(self) -> None:
        sm = TakeoverStateMachine()
        sm.trigger_awaiting_human("sim-1", reason="permissions")
        results: list[tuple[str, str | None]] = []
        lock = threading.Lock()

        def waiter() -> None:
            res = sm.await_human_handback("sim-1", timeout_seconds=5.0)
            with lock:
                results.append(res)

        t1 = threading.Thread(target=waiter)
        t2 = threading.Thread(target=waiter)
        t1.start()
        t2.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and sm.snapshot_state("sim-1")["waiting_count"] < 2:
            time.sleep(0.01)
        self.assertEqual(sm.snapshot_state("sim-1")["waiting_count"], 2)
        sm.handback("sim-1", note="ok")
        t1.join(timeout=2.0)
        t2.join(timeout=2.0)
        self.assertEqual(results, [("handed_back", "ok"), ("handed_back", "ok")])
        self.assertEqual(sm.snapshot_state("sim-1")["waiting_count"], 0)

    def test_notification_bridge_emit_outside_lock(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        class SlowSink:
            def emit(self, intent: dict) -> None:
                if intent["resource"]["id"] == "s-slow":
                    entered.set()
                    release.wait(timeout=5.0)

            def resolve(self, dedupe_key: str, *, resolution: str) -> None:
                del dedupe_key, resolution

        bridge = TakeoverNotificationBridge(sink=SlowSink())
        t = threading.Thread(target=lambda: bridge.emit_takeover_required("s-slow", reason="login"))
        t.start()
        self.assertTrue(entered.wait(timeout=2.0))
        done = threading.Event()

        def emit_other() -> None:
            bridge.emit_takeover_required("s-fast", reason="manual")
            done.set()

        t2 = threading.Thread(target=emit_other)
        t2.start()
        self.assertTrue(done.wait(timeout=1.0))
        t2.join(timeout=1.0)
        release.set()
        t.join(timeout=2.0)

    def test_pop_bridge_token_prefers_plugin_prefix(self) -> None:
        old_env = dict(os.environ)
        try:
            os.environ["SOIADECK_PLUGIN_IOS_SIM_MCP_TOKEN"] = "ios-new"
            os.environ["SOIADECK_IOS_SIM_MCP_TOKEN"] = "ios-old"
            self.assertEqual(pop_bridge_token(), "ios-new")
            self.assertNotIn("SOIADECK_PLUGIN_IOS_SIM_MCP_TOKEN", os.environ)
            self.assertNotIn("SOIADECK_IOS_SIM_MCP_TOKEN", os.environ)
        finally:
            os.environ.clear()
            os.environ.update(old_env)


if __name__ == "__main__":
    unittest.main()
