"""Takeover barrier, 11 MCP tools, and 0600 UDS auth tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import stat
import sys
import tempfile
import threading
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.mcp_token_uds import InMemoryTokenStore, IosSimUdsServer, pop_bridge_token
from backend.mcp_tools import IosSimMcpDispatcher
from backend.process_ledger import SimulatorProcessLedger
from backend.session_manager import SimulatorSessionManager
from backend.takeover_notifications import InMemoryNotificationSink, TakeoverNotificationBridge
from backend.takeover_state import TakeoverStateMachine
from tests.fakes import FakeInputDriver, FakeSimulatorBackend, UDID_A


def _uds_call(sock_path: str, payload: dict) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(5.0)
        conn.connect(sock_path)
        conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))


class TestTakeoverAndMcp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_root = Path(self._tmp.name)
        self.backend = FakeSimulatorBackend()
        self.input_driver = FakeInputDriver()
        self.takeover = TakeoverStateMachine()
        self.sink = InMemoryNotificationSink()
        self.notifications = TakeoverNotificationBridge(sink=self.sink)
        self.ledger = SimulatorProcessLedger(self.data_root)
        self.manager = SimulatorSessionManager(
            backend=self.backend,
            input_driver=self.input_driver,
            takeover=self.takeover,
            ledger=self.ledger,
            data_root=self.data_root,
            stream_format="png",
        )
        self.dispatcher = IosSimMcpDispatcher(
            manager=self.manager,
            takeover=self.takeover,
            notifications=self.notifications,
        )

    def tearDown(self) -> None:
        self.manager.shutdown_all(shutdown_managed_devices=False)
        self._tmp.cleanup()

    def test_all_11_tools_and_takeover_barrier(self) -> None:
        tools = {item["name"] for item in self.dispatcher.list_tools()}
        expected = {
            "ios_sim_list_devices",
            "ios_sim_boot",
            "ios_sim_shutdown",
            "ios_sim_screenshot",
            "ios_sim_tap",
            "ios_sim_swipe",
            "ios_sim_type",
            "ios_sim_action",
            "ios_sim_logs",
            "ios_sim_status",
            "ios_sim_request_human_takeover",
        }
        self.assertEqual(tools, expected)

        sid = "sess-mcp-1"
        res_list = self.dispatcher.call_tool(sid, "ios_sim_list_devices", {})
        self.assertFalse(res_list["isError"])
        self.assertEqual(len(res_list["structuredContent"]["devices"]), 3)

        res_boot = self.dispatcher.call_tool(sid, "ios_sim_boot", {"udid": UDID_A})
        self.assertFalse(res_boot["isError"])
        self.assertEqual(res_boot["structuredContent"]["pane_state"], "ok")

        res_shot = self.dispatcher.call_tool(sid, "ios_sim_screenshot", {})
        self.assertFalse(res_shot["isError"])
        self.assertEqual(max(res_shot["structuredContent"]["width"], res_shot["structuredContent"]["height"]), 1600)

        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_tap", {"x": 0.5, "y": 0.5})["isError"])
        self.assertFalse(
            self.dispatcher.call_tool(sid, "ios_sim_swipe", {"from_x": 0.5, "from_y": 0.8, "to_x": 0.5, "to_y": 0.2})["isError"]
        )
        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_type", {"text": "hello", "submit": True})["isError"])
        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_action", {"action": "appearance", "appearance": "dark"})["isError"])
        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_action", {"action": "open_url", "url": "https://example.com"})["isError"])
        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_action", {"action": "launch_app", "bundle_id": "com.apple.Preferences"})["isError"])
        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_action", {"action": "terminate_app", "bundle_id": "com.apple.Preferences"})["isError"])
        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_logs", {"last": "30s", "limit": 5})["isError"])

        # Enter human takeover and verify every non-allowlisted tool is blocked.
        self.takeover.enter_takeover(sid, by="button", reason="manual")
        for blocked in (
            ("ios_sim_screenshot", {}),
            ("ios_sim_tap", {"x": 0.1, "y": 0.2}),
            ("ios_sim_swipe", {"from_x": 0.1, "from_y": 0.2, "to_x": 0.3, "to_y": 0.4}),
            ("ios_sim_type", {"text": "secret"}),
            ("ios_sim_action", {"action": "home"}),
            ("ios_sim_logs", {"last": "10s"}),
            ("ios_sim_list_devices", {}),
            ("ios_sim_shutdown", {}),
        ):
            blocked_res = self.dispatcher.call_tool(sid, blocked[0], blocked[1])
            self.assertTrue(blocked_res["isError"], blocked[0])
            self.assertEqual(blocked_res["structuredContent"]["error"]["code"], "ios_simulator.takeover_required")

        status_res = self.dispatcher.call_tool(sid, "ios_sim_status", {})
        self.assertFalse(status_res["isError"])
        self.assertEqual(status_res["structuredContent"]["control_state"], "human_takeover")

        # Handback restores Agent tools.
        self.takeover.handback(sid, note="password=supersecret done")
        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_screenshot", {})["isError"])
        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_shutdown", {})["isError"])

    def test_request_human_takeover_emits_notification_and_sanitizes_note(self) -> None:
        sid = "sess-wait-1"
        self.manager.device_operation(sid, action="boot", udid=UDID_A)
        result_holder: dict = {}

        def _worker() -> None:
            result_holder["res"] = self.dispatcher.call_tool(
                sid,
                "ios_sim_request_human_takeover",
                {"reason": "login", "timeout_seconds": 5.0},
            )

        t = threading.Thread(target=_worker)
        t.start()
        deadline = threading.Event()
        for _ in range(50):
            if self.takeover.snapshot_state(sid)["control_state"] == "awaiting_human" and self.sink.active:
                break
            deadline.wait(0.02)
        self.assertEqual(self.takeover.snapshot_state(sid)["control_state"], "awaiting_human")
        self.assertTrue(self.sink.active)
        # Blocked during awaiting_human too.
        shot_err = self.dispatcher.call_tool(sid, "ios_sim_screenshot", {})
        self.assertTrue(shot_err["isError"])
        self.assertEqual(shot_err["structuredContent"]["error"]["code"], "ios_simulator.takeover_required")

        self.takeover.handback(sid, note="Signed in; token=abc123xyz")
        t.join(timeout=3.0)
        self.assertFalse(t.is_alive())
        res = result_holder["res"]
        self.assertFalse(res["isError"])
        note = res["structuredContent"]["summary"]["human_note"]
        self.assertNotIn("abc123xyz", note)
        self.assertIn("[REDACTED]", note)
        self.assertFalse(self.sink.active)

    def test_early_handback_during_notification_never_loses_wakeup(self) -> None:
        sid = "sess-early-hb"
        self.manager.device_operation(sid, action="boot", udid=UDID_A)
        takeover_ref = self.takeover

        class _HandbackDuringEmit:
            def __init__(self) -> None:
                self.resolved: list[str] = []

            def emit_takeover_required(self, session_id: str, *, reason: str) -> bool:
                takeover_ref.handback(session_id, note="early token=secret999")
                return True

            def resolve_takeover_required(self, session_id: str, *, resolution: str = "handed_back") -> bool:
                self.resolved.append(resolution)
                return True

        sink = _HandbackDuringEmit()
        dispatcher = IosSimMcpDispatcher(manager=self.manager, takeover=self.takeover, notifications=sink)
        res = dispatcher.call_tool(sid, "ios_sim_request_human_takeover", {"reason": "login", "timeout_seconds": 5.0})
        self.assertFalse(res["isError"])
        self.assertEqual(res["structuredContent"]["status"], "handed_back")
        self.assertIn("[REDACTED]", res["structuredContent"]["summary"]["human_note"])
        self.assertNotIn("secret999", res["structuredContent"]["summary"]["human_note"])
        self.assertEqual(sink.resolved, ["handed_back"])

    def test_wait_timeout_preserves_awaiting_human_barrier_until_handback_or_cancel(self) -> None:
        sid = "sess-timeout-barrier"
        self.manager.device_operation(sid, action="boot", udid=UDID_A)

        timeout_res = self.dispatcher.call_tool(
            sid,
            "ios_sim_request_human_takeover",
            {"reason": "login", "timeout_seconds": 0.06},
        )
        self.assertTrue(timeout_res["isError"])
        self.assertEqual(timeout_res["structuredContent"]["error"]["code"], "ios_simulator.timeout")
        snap = self.takeover.snapshot_state(sid)
        self.assertEqual(snap["control_state"], "awaiting_human")
        self.assertEqual(snap["control_reason"], "login")
        self.assertEqual(snap["waiting_count"], 0)
        self.assertTrue(self.sink.active)

        # Agent tools must remain blocked after a short wait timeout.
        for tool_name, args in (
            ("ios_sim_screenshot", {}),
            ("ios_sim_tap", {"x": 0.5, "y": 0.5}),
            ("ios_sim_type", {"text": "bypass"}),
        ):
            blocked = self.dispatcher.call_tool(sid, tool_name, args)
            self.assertTrue(blocked["isError"], tool_name)
            self.assertEqual(blocked["structuredContent"]["error"]["code"], "ios_simulator.takeover_required")

        # Explicit handback releases the barrier.
        self.takeover.handback(sid, note="done")
        self.notifications.resolve_takeover_required(sid, resolution="handed_back")
        self.assertEqual(self.takeover.snapshot_state(sid)["control_state"], "agent_active")
        self.assertFalse(self.dispatcher.call_tool(sid, "ios_sim_screenshot", {})["isError"])

        # Explicit cancel_wait also releases a timed-out awaiting_human barrier.
        timeout_res2 = self.dispatcher.call_tool(
            sid,
            "ios_sim_request_human_takeover",
            {"reason": "2fa", "timeout_seconds": 0.06},
        )
        self.assertTrue(timeout_res2["isError"])
        self.assertEqual(self.takeover.snapshot_state(sid)["control_state"], "awaiting_human")
        self.takeover.cancel_wait(sid)
        self.assertEqual(self.takeover.snapshot_state(sid)["control_state"], "agent_active")

    def test_uds_server_permissions_and_auth(self) -> None:
        store = InMemoryTokenStore()
        token = store.issue("s1", "agent-1", "prof-1")
        sock_dir = self.data_root / "uds"
        server = IosSimUdsServer(dispatcher=self.dispatcher, token_store=store, socket_dir=sock_dir)
        sock_path = server.start()
        try:
            mode = stat.S_IMODE(os.stat(sock_path).st_mode)
            self.assertEqual(mode, 0o600)
            bad = _uds_call(
                sock_path,
                {"session_id": "s1", "agent_id": "agent-1", "profile_id": "prof-1", "token": "wrong", "method": "ping"},
            )
            self.assertEqual(bad, {"ok": False, "error": "unauthorized"})
            good = _uds_call(
                sock_path,
                {"session_id": "s1", "agent_id": "agent-1", "profile_id": "prof-1", "token": token, "method": "tools/list"},
            )
            self.assertTrue(good["ok"])
            self.assertEqual(len(good["result"]["tools"]), 11)
        finally:
            server.stop()

    def test_pop_bridge_token_strips_all_soiadeck_env(self) -> None:
        os.environ["SOIADECK_IOS_SIM_MCP_TOKEN"] = "ephemeral-secret"
        os.environ["SOIADECK_OTHER_SECRET"] = "should-be-removed"
        popped = pop_bridge_token()
        self.assertEqual(popped, "ephemeral-secret")
        self.assertNotIn("SOIADECK_IOS_SIM_MCP_TOKEN", os.environ)
        self.assertNotIn("SOIADECK_OTHER_SECRET", os.environ)

    def test_numeric_argument_validation(self) -> None:
        sid = "sess-num-1"
        self.manager.device_operation(sid, action="boot", udid=UDID_A)
        for tool_name, bad_args in (
            ("ios_sim_tap", {"x": 0.5}),
            ("ios_sim_tap", {"x": True, "y": 0.5}),
            ("ios_sim_tap", {"x": "0.5", "y": 0.5}),
            ("ios_sim_tap", {"x": float("nan"), "y": 0.5}),
            ("ios_sim_swipe", {"from_x": 0.1, "from_y": 0.2, "to_x": 0.3}),
            ("ios_sim_swipe", {"from_x": 0.1, "from_y": 0.2, "to_x": 0.3, "to_y": 0.4, "duration_ms": "fast"}),
            ("ios_sim_swipe", {"from_x": 0.1, "from_y": 0.2, "to_x": 0.3, "to_y": 0.4, "duration_ms": True}),
            ("ios_sim_request_human_takeover", {"reason": "login", "timeout_seconds": "bad"}),
            ("ios_sim_request_human_takeover", {"reason": "login", "timeout_seconds": False}),
            ("ios_sim_request_human_takeover", {"reason": "login", "timeout_seconds": float("inf")}),
        ):
            res = self.dispatcher.call_tool(sid, tool_name, bad_args)
            self.assertTrue(res["isError"], f"{tool_name} {bad_args}")
            self.assertEqual(res["structuredContent"]["error"]["code"], "request.invalid_payload")


if __name__ == "__main__":
    unittest.main()
