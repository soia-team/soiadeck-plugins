"""HTTP contract, pane state machine, exclusivity lock, SSE stream, and ledger tests."""

from __future__ import annotations

import http.client
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.http_server import IosSimHttpRuntime, IosSimRequestHandler, IosSimThreadingHTTPServer
from backend.process_ledger import SimulatorProcessLedger
from backend.session_manager import SimulatorSessionManager
from backend.takeover_notifications import InMemoryNotificationSink, TakeoverNotificationBridge
from backend.takeover_state import TakeoverStateMachine
from tests.fakes import FakeInputDriver, FakeSimulatorBackend, UDID_A, UDID_B


class TestSessionsAndHttp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_root = Path(self._tmp.name)
        self.backend = FakeSimulatorBackend()
        self.input_driver = FakeInputDriver()
        self.takeover = TakeoverStateMachine()
        self.notifications = TakeoverNotificationBridge(sink=InMemoryNotificationSink())
        self.ledger = SimulatorProcessLedger(self.data_root)
        self.manager = SimulatorSessionManager(
            backend=self.backend,
            input_driver=self.input_driver,
            takeover=self.takeover,
            ledger=self.ledger,
            data_root=self.data_root,
            frame_fps=5,
            stream_format="png",
        )
        self.token = "test-plugin-token-123"
        self.runtime = IosSimHttpRuntime(
            manager=self.manager,
            takeover=self.takeover,
            notifications=self.notifications,
            proxy_token=self.token,
            heartbeat_s=0.3,
        )
        self.server = IosSimThreadingHTTPServer(("127.0.0.1", 0), IosSimRequestHandler, self.runtime)
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.runtime.shutdown_event.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2.0)
        self.manager.shutdown_all(shutdown_managed_devices=True)
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict | None = None, *, token: str | None = None) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        headers = {}
        eff_token = self.token if token is None else token
        if eff_token:
            headers["X-SoiaDeck-Proxy-Token"] = eff_token
        payload = None
        if body is not None:
            payload = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, json.loads(raw)

    def test_auth_health_and_runtime_states(self) -> None:
        status, payload = self._req("GET", "/api/plugins/ios-simulator/health", token="")
        self.assertEqual(status, 403)
        self.assertEqual(payload["code"], "auth.proxy_token_invalid")

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        conn.request("GET", "/api/plugins/ios-simulator/health", headers={"X-SoiaDeck-Plugin-Token": self.token})
        wrong_hdr_resp = conn.getresponse()
        wrong_hdr_resp.read()
        conn.close()
        self.assertEqual(wrong_hdr_resp.status, 403)

        status, health = self._req("GET", "/api/plugins/ios-simulator/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["state"], "idle")
        self.assertTrue(health["mcp_uds_ready"])

        self.backend.runtime_mode = "noxcode"
        _, st = self._req("GET", "/api/plugins/ios-simulator/runtime-status")
        self.assertEqual(st["state"], "noxcode")
        _, s_state = self._req("GET", "/api/plugins/ios-simulator/sessions/s-noxcode/state")
        self.assertEqual(s_state["pane_state"], "noxcode")

        self.backend.runtime_mode = "nosim"
        _, st = self._req("GET", "/api/plugins/ios-simulator/runtime-status")
        self.assertEqual(st["state"], "nosim")
        _, s_state = self._req("GET", "/api/plugins/ios-simulator/sessions/s-nosim/state")
        self.assertEqual(s_state["pane_state"], "nosim")

        self.backend.runtime_mode = "ok"
        _, s_load = self._req("GET", "/api/plugins/ios-simulator/sessions/s-load/state")
        self.assertEqual(s_load["pane_state"], "loading")

        self.backend.fail_boot = True
        st_code, _ = self._req("POST", "/api/plugins/ios-simulator/sessions/s-fail/device", {"action": "boot", "udid": UDID_A})
        self.assertEqual(st_code, 502)
        _, s_fail = self._req("GET", "/api/plugins/ios-simulator/sessions/s-fail/state")
        self.assertEqual(s_fail["pane_state"], "fail")

    def test_device_lifecycle_busy_lock_and_human_barrier(self) -> None:
        # Select shutdown device -> pane_state off.
        code, st = self._req(
            "POST",
            "/api/plugins/ios-simulator/sessions/s1/device",
            {"action": "select", "udid": UDID_A, "session_title": "Session One"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(st["pane_state"], "off")

        # Boot -> pane_state ok and recorded in ledger.
        code, st = self._req(
            "POST",
            "/api/plugins/ios-simulator/sessions/s1/device",
            {"action": "boot", "udid": UDID_A, "session_title": "Session One"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(st["pane_state"], "ok")
        self.assertIn(UDID_A, self.ledger.list_booted_devices())

        # Second session selecting same UDID hits 409 busy.
        code, busy_err = self._req(
            "POST",
            "/api/plugins/ios-simulator/sessions/s2/device",
            {"action": "select", "udid": UDID_A, "session_title": "Session Two"},
        )
        self.assertEqual(code, 409)
        self.assertEqual(busy_err["code"], "ios_simulator.device_busy")
        self.assertEqual(busy_err["details"]["owner_session_id"], "s1")
        _, s2_state = self._req("GET", "/api/plugins/ios-simulator/sessions/s2/state")
        self.assertEqual(s2_state["pane_state"], "busy")
        self.assertEqual(s2_state["busy_owner"]["session_id"], "s1")

        # Switch s2 to idle device UDID_B succeeds.
        code, s2_ok = self._req(
            "POST",
            "/api/plugins/ios-simulator/sessions/s2/device",
            {"action": "select", "udid": UDID_B},
        )
        self.assertEqual(code, 200)
        self.assertEqual(s2_ok["device_udid"], UDID_B)

        # Agent active rejects human input and device action with 409 takeover_required.
        self.takeover.begin_tool_execution("s1", "ios_sim_tap")
        code, err = self._req("POST", "/api/plugins/ios-simulator/sessions/s1/input", {"type": "tap", "x": 0.5, "y": 0.5})
        self.assertEqual(code, 409)
        self.assertEqual(err["code"], "ios_simulator.takeover_required")
        code, err = self._req(
            "POST",
            "/api/plugins/ios-simulator/sessions/s1/device-action",
            {"action": "appearance", "appearance": "dark"},
        )
        self.assertEqual(code, 409)
        self.assertEqual(err["code"], "ios_simulator.takeover_required")

        # Manual takeover allows human input & device actions without emitting takeover-required.
        code, ctrl = self._req("POST", "/api/plugins/ios-simulator/sessions/s1/control", {"action": "takeover"})
        self.assertEqual(code, 200)
        self.assertEqual(ctrl["control_state"], "human_takeover")
        self.assertEqual(self.notifications.sink.active, {})
        self.assertEqual(self.notifications.sink.events, [])
        code, tap_res = self._req("POST", "/api/plugins/ios-simulator/sessions/s1/input", {"type": "tap", "x": 0.4, "y": 0.6})
        self.assertEqual(code, 200)
        self.assertTrue(tap_res["ok"])
        for bad_dur in ("fast", True, 12.5):
            code, bad_swipe = self._req(
                "POST",
                "/api/plugins/ios-simulator/sessions/s1/input",
                {"type": "swipe", "from_x": 0.2, "from_y": 0.8, "to_x": 0.2, "to_y": 0.2, "duration_ms": bad_dur},
            )
            self.assertEqual(code, 400)
            self.assertEqual(bad_swipe["code"], "request.invalid_payload")
        code, act_res = self._req(
            "POST",
            "/api/plugins/ios-simulator/sessions/s1/device-action",
            {"action": "appearance", "appearance": "dark"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(act_res["appearance"], "dark")

        for hw_action in ("home", "lock"):
            code, hw_res = self._req(
                "POST",
                "/api/plugins/ios-simulator/sessions/s1/device-action",
                {"action": hw_action},
            )
            self.assertEqual(code, 200)
            self.assertEqual(hw_res["action"], hw_action)
            self.assertEqual(hw_res["state"]["session_id"], "s1")
            self.assertEqual(hw_res["state"]["device_udid"], UDID_A)

        # Screenshot is clamped <= 1600px.
        code, shot = self._req(
            "POST",
            "/api/plugins/ios-simulator/sessions/s1/capture",
            {"action": "screenshot", "note": "check"},
        )
        self.assertEqual(code, 200)
        self.assertLessEqual(max(shot["width"], shot["height"]), 1600)

        # Recording start/stop tracks process ledger and cleans up.
        code, rec_start = self._req("POST", "/api/plugins/ios-simulator/sessions/s1/capture", {"action": "record_start"})
        self.assertEqual(code, 200)
        self.assertTrue(rec_start["recording"])
        self.assertEqual(len(self.ledger.read_recording_entries()), 1)
        code, rec_stop = self._req("POST", "/api/plugins/ios-simulator/sessions/s1/capture", {"action": "record_stop"})
        self.assertEqual(code, 200)
        self.assertFalse(rec_stop["recording"])
        self.assertEqual(len(self.ledger.read_recording_entries()), 0)

        # Logs and shutdown.
        code, logs = self._req("GET", "/api/plugins/ios-simulator/sessions/s1/logs?last=20s&limit=3")
        self.assertEqual(code, 200)
        self.assertEqual(logs["count"], 3)

        code, bad_logs = self._req("GET", "/api/plugins/ios-simulator/sessions/s1/logs?last=bad")
        self.assertEqual(code, 400)
        self.assertEqual(bad_logs["code"], "request.invalid_payload")

        code, bad_limit = self._req("GET", "/api/plugins/ios-simulator/sessions/s1/logs?limit=abc")
        self.assertEqual(code, 400)
        self.assertEqual(bad_limit["code"], "request.invalid_payload")

        code, off_state = self._req("POST", "/api/plugins/ios-simulator/sessions/s1/device", {"action": "shutdown"})
        self.assertEqual(code, 200)
        self.assertEqual(off_state["pane_state"], "off")

    def test_sse_frames_heartbeat_and_lost_recovery(self) -> None:
        self._req("POST", "/api/plugins/ios-simulator/sessions/s-sse/device", {"action": "boot", "udid": UDID_A})
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        conn.request(
            "GET",
            "/api/plugins/ios-simulator/sessions/s-sse/stream",
            headers={"X-SoiaDeck-Proxy-Token": self.token},
        )
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertIn("text/event-stream", resp.getheader("Content-Type", ""))

        seen_events: list[str] = []
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not ({"state", "frame"} <= set(seen_events)):
            line = resp.readline().decode("utf-8", errors="ignore")
            if line.startswith("event: "):
                seen_events.append(line[7:].strip())
        self.assertIn("state", seen_events)
        self.assertIn("frame", seen_events)
        conn.close()

        # Simulate repeated screenshot failures -> lost -> recovery -> ok.
        self.backend.fail_screenshots_left = 3
        for _ in range(3):
            self.manager._capture_once("s-sse")
        self.assertEqual(self.manager.get_session_state("s-sse")["pane_state"], "lost")
        self.manager._capture_once("s-sse", force_publish=True)
        self.assertEqual(self.manager.get_session_state("s-sse")["pane_state"], "ok")

    def test_boot_completion_does_not_overwrite_released_session(self) -> None:
        entered = threading.Event()
        proceed = threading.Event()
        orig_boot = self.backend.boot_device

        def _slow_boot(udid: str, *, timeout_s: float = 120.0) -> None:
            entered.set()
            proceed.wait(timeout=3.0)
            orig_boot(udid, timeout_s=timeout_s)

        self.backend.boot_device = _slow_boot  # type: ignore[method-assign]
        t = threading.Thread(
            target=lambda: self.manager.device_operation("s-race", action="boot", udid=UDID_A),
        )
        t.start()
        self.assertTrue(entered.wait(timeout=2.0))
        self.manager.device_operation("s-race", action="release")
        proceed.set()
        t.join(timeout=3.0)
        self.assertFalse(t.is_alive())
        state = self.manager.get_session_state("s-race")
        self.assertIsNone(state["device_udid"])
        self.assertNotEqual(state["pane_state"], "ok")

    def test_takeover_notification_only_on_agent_awaiting_human(self) -> None:
        from backend.mcp_tools import IosSimMcpDispatcher

        sid = "s-notify-check"
        code, ctrl = self._req("POST", f"/api/plugins/ios-simulator/sessions/{sid}/control", {"action": "takeover"})
        self.assertEqual(code, 200)
        self.assertEqual(ctrl["control_state"], "human_takeover")
        self.assertEqual(self.notifications.sink.active, {})
        self.assertEqual(self.notifications.sink.events, [])

        self._req("POST", f"/api/plugins/ios-simulator/sessions/{sid}/control", {"action": "handback"})
        dispatcher = IosSimMcpDispatcher(
            manager=self.manager,
            takeover=self.takeover,
            notifications=self.notifications,
        )
        result_holder: dict = {}

        def _worker() -> None:
            result_holder["res"] = dispatcher.call_tool(
                sid,
                "ios_sim_request_human_takeover",
                {"reason": "login", "timeout_seconds": 3.0},
            )

        t = threading.Thread(target=_worker)
        t.start()
        for _ in range(50):
            if self.takeover.snapshot_state(sid)["control_state"] == "awaiting_human":
                break
            time.sleep(0.02)
        self.assertEqual(self.takeover.snapshot_state(sid)["control_state"], "awaiting_human")
        emits = [ev for ev in self.notifications.sink.events if ev[0] == "emit"]
        self.assertEqual(len(emits), 1)
        self.assertIn(f"ios-sim-takeover:{sid}", self.notifications.sink.active)

        code, hb = self._req("POST", f"/api/plugins/ios-simulator/sessions/{sid}/control", {"action": "handback"})
        self.assertEqual(code, 200)
        self.assertEqual(hb["control_state"], "agent_active")
        t.join(timeout=3.0)
        self.assertFalse(t.is_alive())
        self.assertFalse(result_holder["res"]["isError"])
        self.assertEqual(self.notifications.sink.active, {})

    def test_concurrent_start_recording_rejects_second_caller_without_orphan(self) -> None:
        from backend.errors import SimulatorError

        self._req("POST", "/api/plugins/ios-simulator/sessions/s-rec-race/device", {"action": "boot", "udid": UDID_A})
        entered = threading.Event()
        proceed = threading.Event()
        orig_start = self.backend.start_recording
        spawn_count = 0

        def _slow_start(udid: str, output_path: Path):
            nonlocal spawn_count
            spawn_count += 1
            entered.set()
            proceed.wait(timeout=3.0)
            return orig_start(udid, output_path)

        self.backend.start_recording = _slow_start  # type: ignore[method-assign]
        results: list[tuple[str, object]] = []

        def _caller(tag: str) -> None:
            try:
                res = self.manager.start_recording("s-rec-race")
                results.append((tag, res))
            except SimulatorError as exc:
                results.append((tag, exc))

        t1 = threading.Thread(target=_caller, args=("first",))
        t1.start()
        self.assertTrue(entered.wait(timeout=2.0))
        _caller("second")
        proceed.set()
        t1.join(timeout=3.0)
        self.assertFalse(t1.is_alive())
        self.assertEqual(spawn_count, 1)
        by_tag = dict(results)
        self.assertIsInstance(by_tag["first"], dict)
        self.assertIsInstance(by_tag["second"], SimulatorError)
        self.assertEqual(by_tag["second"].code, "ios_simulator.recording_active")
        self.manager.stop_recording("s-rec-race")

    def test_simctl_start_recording_uses_devnull_stderr_and_macos_swipe_unsupported(self) -> None:
        import subprocess
        from unittest import mock
        from backend.errors import SimulatorError
        from backend.simctl_driver import MacosSimulatorInputDriver, XcrunSimctlBackend

        backend = XcrunSimctlBackend()
        fake_proc = mock.MagicMock()
        fake_proc.pid = 12345
        with (
            mock.patch.object(backend, "_xcrun_path", return_value="/usr/bin/xcrun"),
            mock.patch("backend.simctl_driver.subprocess.Popen", return_value=fake_proc) as popen_mock,
            tempfile.TemporaryDirectory() as tmp,
        ):
            backend.start_recording(UDID_A, Path(tmp) / "out.mp4")
            self.assertEqual(popen_mock.call_args.kwargs["stderr"], subprocess.DEVNULL)

        driver = MacosSimulatorInputDriver(self.backend)
        with self.assertRaises(SimulatorError) as ctx:
            driver.swipe(UDID_A, 0.2, 0.8, 0.2, 0.2, 250)
        self.assertEqual(ctx.exception.code, "ios_simulator.swipe_unsupported")
        self.assertEqual(ctx.exception.http_status, 501)

    def test_recording_duration_limit_and_total_quota(self) -> None:
        import os
        from backend.session_manager import SimulatorSessionManager

        limited = SimulatorSessionManager(
            backend=self.backend,
            input_driver=self.input_driver,
            takeover=self.takeover,
            ledger=self.ledger,
            data_root=self.data_root,
            max_recording_duration_s=0.15,
            max_recordings_total_bytes=120,
        )
        try:
            rec_dir = self.data_root / "recordings"
            rec_dir.mkdir(parents=True, exist_ok=True)
            old_mp4 = rec_dir / "ios-sim-old.mp4"
            new_mp4 = rec_dir / "ios-sim-new.mp4"
            old_mp4.write_bytes(b"x" * 100)
            new_mp4.write_bytes(b"y" * 100)
            now = time.time()
            os.utime(old_mp4, (now - 300, now - 300))
            os.utime(new_mp4, (now - 10, now - 10))

            limited.device_operation("s-limit", action="boot", udid=UDID_A)
            started = limited.start_recording("s-limit")
            self.assertTrue(started["recording"])
            # Quota reconciliation evicts oldest recording before starting.
            self.assertFalse(old_mp4.exists())
            self.assertTrue(new_mp4.exists())

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if not limited.get_session_state("s-limit")["recording"]:
                    break
                time.sleep(0.05)
            self.assertFalse(limited.get_session_state("s-limit")["recording"])
            self.assertEqual(len(self.ledger.read_recording_entries()), 0)
        finally:
            limited.shutdown_all(shutdown_managed_devices=False)


if __name__ == "__main__":
    unittest.main()
