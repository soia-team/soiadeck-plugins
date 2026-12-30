"""Concurrency, counted barrier, udid window matching, and SOIADECK_PLUGIN_* env tests."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.errors import SimulatorError
from backend.mcp_token_uds import pop_bridge_token
from backend.process_ledger import SimulatorProcessLedger
from backend.session_manager import MAX_ATTACH_RECORDING_BYTES, SimulatorSessionManager
from backend.simctl_driver import MacosSimulatorInputDriver, select_simulator_window_index
from backend.takeover_notifications import TakeoverNotificationBridge
from backend.takeover_state import TakeoverStateMachine
from tests.fakes import FakeInputDriver, FakeSimulatorBackend, UDID_A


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

        # Qualified build suffix with exact name + OS boundaries matches cleanly.
        self.assertEqual(
            select_simulator_window_index(
                ["iPhone 16 Pro — iOS 18.2", "iPhone 16 — iOS 18.2 (22C150)"],
                udid="QUAL",
                device_name="iPhone 16",
                os_version="iOS 18.2",
            ),
            2,
        )

        # Substring cross-window collisions and wrong-OS windows must fail closed.
        for bad_titles, udid, dev_name, os_ver in (
            (["iPhone 16 Pro — iOS 18.2"], "U1", "iPhone 16", "iOS 18.2"),
            (["My iPhone 16 — iOS 18.2"], "U1", "iPhone 16", "iOS 18.2"),
            (["iPhone 16 — iOS 18.2.1"], "U1", "iPhone 16", "iOS 18.2"),
            (["iPhone 16 — iOS 18.4"], "U1", "iPhone 16", "iOS 18.2"),
            (["Device (11111111-2222-3333-4444-555555555555-extra)"], "11111111-2222-3333-4444-555555555555", None, None),
            (["Device 11112222"], "1111", None, None),
        ):
            with self.subTest(bad_titles=bad_titles, udid=udid, dev_name=dev_name, os_ver=os_ver):
                with self.assertRaisesRegex(ValueError, "simulator_window_missing"):
                    select_simulator_window_index(
                        bad_titles,
                        udid=udid,
                        device_name=dev_name,
                        os_version=os_ver,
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

    def test_session_init_probe_runtime_runs_outside_manager_lock(self) -> None:
        entered = threading.Event()
        release = threading.Event()
        block_next = threading.Event()

        class _SlowProbeBackend(FakeSimulatorBackend):
            def probe_runtime(self) -> dict:
                if block_next.is_set():
                    entered.set()
                    release.wait(timeout=5.0)
                return super().probe_runtime()

        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp)
            backend = _SlowProbeBackend()
            manager = SimulatorSessionManager(
                backend=backend,
                input_driver=FakeInputDriver(),
                takeover=TakeoverStateMachine(),
                ledger=SimulatorProcessLedger(data_root),
                data_root=data_root,
                stream_format="png",
            )
            try:
                # Warm one existing session first.
                existing_state = manager.get_session_state("s-existing")
                self.assertEqual(existing_state["session_id"], "s-existing")

                block_next.set()
                new_state_box: list[dict] = []
                t_new = threading.Thread(target=lambda: new_state_box.append(manager.get_session_state("s-new")))
                t_new.start()
                self.assertTrue(entered.wait(timeout=2.0))

                # Concurrent read for an already-known session must not block on slow simctl probe.
                read_done = threading.Event()
                read_box: list[dict] = []

                def _read_existing() -> None:
                    read_box.append(manager.get_session_state("s-existing"))
                    read_done.set()

                t_read = threading.Thread(target=_read_existing)
                t_read.start()
                self.assertTrue(read_done.wait(timeout=1.0), "get_session_state blocked while probe_runtime ran")
                t_read.join(timeout=1.0)
                self.assertEqual(read_box[0]["session_id"], "s-existing")

                release.set()
                t_new.join(timeout=2.0)
                self.assertEqual(new_state_box[0]["session_id"], "s-new")
            finally:
                release.set()
                manager.shutdown_all(shutdown_managed_devices=False)

    def test_stop_recording_includes_data_b64_within_limit_and_omits_when_oversize(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp)
            backend = FakeSimulatorBackend()
            manager = SimulatorSessionManager(
                backend=backend,
                input_driver=FakeInputDriver(),
                takeover=TakeoverStateMachine(),
                ledger=SimulatorProcessLedger(data_root),
                data_root=data_root,
                stream_format="png",
            )
            try:
                manager.device_operation("s-rec", action="boot", udid=UDID_A)
                manager.start_recording("s-rec")
                stopped = manager.stop_recording("s-rec")
                self.assertEqual(stopped["mime_type"], "video/mp4")
                self.assertIsInstance(stopped["data_b64"], str)
                self.assertTrue(stopped["data_b64"])

                # Oversized recordings must omit inline data_b64 rather than exceeding the host bridge limit.
                manager.start_recording("s-rec")
                active = manager._sessions["s-rec"].active_recording
                assert active is not None
                active.output_path.write_bytes(b"\x00" * (MAX_ATTACH_RECORDING_BYTES + 16))
                stopped_big = manager.stop_recording("s-rec")
                self.assertIsNone(stopped_big["data_b64"])
            finally:
                manager.shutdown_all(shutdown_managed_devices=False)


if __name__ == "__main__":
    unittest.main()
