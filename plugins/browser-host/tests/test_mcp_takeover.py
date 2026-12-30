"""Standalone verification tests for browser-host MCP, takeover barrier, and notifications."""

from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.mcp_errors import BrowserToolError
from backend.mcp_tools import InMemoryStubPageEngine, encode_solid_png, phase1_tool_definitions, read_png_dimensions
from backend.mcp_takeover_service import P13BrowserService
from backend.takeover_notifications import InMemoryNotificationSink
from backend.takeover_state import DEFAULT_TAKEOVER_WAIT_SECONDS, MAX_TAKEOVER_WAIT_SECONDS, TakeoverStateMachine


def _rpc_roundtrip(proc: subprocess.Popen[str], msg: dict[str, object]) -> dict[str, object]:
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    assert line, "stdio bridge terminated unexpectedly"
    return json.loads(line)


class P13McpTakeoverTests(unittest.TestCase):
    """Verifies UDS memory token gate, MCP tools, full takeover barrier, and notification lifecycle."""

    def test_stdio_uds_tools_and_oversize_screenshot_clamp(self) -> None:
        engine = InMemoryStubPageEngine(
            route_catalog={
                "https://docs.example.test/start?token=secret-tok-123": {
                    "title": "Workspace Docs",
                    "screenshot_size": (2400, 1800),
                    "elements": [
                        {"ref": "e1", "role": "textbox", "name": "Query"},
                        {"ref": "e2", "role": "textbox", "name": "Search Filter", "value": "public-item"},
                        {"ref": "e3", "role": "button", "name": "Search"},
                    ],
                },
            }
        )
        enabled = [True]
        sink = InMemoryNotificationSink()
        service = P13BrowserService(engine=engine, notification_sink=sink, is_enabled=lambda: enabled[0])
        sock_path = service.start_uds()
        try:
            st_mode = stat.S_IMODE(Path(sock_path).stat().st_mode)
            self.assertEqual(st_mode, 0o600)

            sid = "sess-p13-1"
            aid = "agent-claude"
            pid = "prof-default"
            token = service.token_store.issue(sid, aid, pid)
            self.assertGreaterEqual(len(token), 40)

            with tempfile.TemporaryDirectory(prefix="bh-test-") as td:
                env = os.environ.copy()
                env["PYTHONPATH"] = str(PLUGIN_ROOT)
                env["SOIADECK_BROWSER_MCP_TOKEN"] = token
                env["SOIADECK_EXTRA_SECRET"] = "must-be-cleared"
                proc = subprocess.Popen(
                    [
                        sys.executable,
                        "-P",
                        "-m",
                        "backend.mcp_token_uds",
                        "--socket",
                        sock_path,
                        "--session-id",
                        sid,
                        "--agent-id",
                        aid,
                        "--profile-id",
                        pid,
                    ],
                    cwd=td,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                )
                try:
                    init_res = _rpc_roundtrip(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
                    self.assertEqual(init_res["result"]["serverInfo"]["name"], "soiadeck-browser-host")

                    list_res = _rpc_roundtrip(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                    tool_names = {t["name"] for t in list_res["result"]["tools"]}
                    self.assertTrue(
                        {
                            "browser_open",
                            "browser_navigate",
                            "browser_screenshot",
                            "browser_snapshot",
                            "browser_pages",
                            "browser_close",
                            "browser_request_human_takeover",
                            "browser_click",
                            "browser_type",
                            "browser_scroll",
                            "browser_wait",
                        }.issubset(tool_names)
                    )

                    open_res = _rpc_roundtrip(
                        proc,
                        {
                            "jsonrpc": "2.0",
                            "id": 3,
                            "method": "tools/call",
                            "params": {"name": "browser_open", "arguments": {"url": "https://docs.example.test/start?token=secret-tok-123"}},
                        },
                    )
                    page_id = open_res["result"]["structuredContent"]["page_id"]
                    self.assertIn("token=REDACTED", open_res["result"]["structuredContent"]["url"])
                    self.assertNotIn("secret-tok-123", open_res["result"]["structuredContent"]["url"])

                    shot_res = _rpc_roundtrip(
                        proc,
                        {
                            "jsonrpc": "2.0",
                            "id": 4,
                            "method": "tools/call",
                            "params": {"name": "browser_screenshot", "arguments": {"page_id": page_id}},
                        },
                    )
                    sc = shot_res["result"]["structuredContent"]
                    self.assertLessEqual(max(sc["width"], sc["height"]), 1600)
                    self.assertFalse(sc["persisted"])
                    self.assertEqual(list(Path(td).iterdir()), [])

                    snap_res = _rpc_roundtrip(
                        proc,
                        {
                            "jsonrpc": "2.0",
                            "id": 5,
                            "method": "tools/call",
                            "params": {"name": "browser_snapshot", "arguments": {"page_id": page_id}},
                        },
                    )
                    elems = {e["ref"]: e for e in snap_res["result"]["structuredContent"]["elements"]}
                    self.assertEqual(elems["e2"]["value"], "public-item")

                    # Toggle disabled fails closed with browser_disabled.
                    enabled[0] = False
                    dis_res = _rpc_roundtrip(
                        proc,
                        {
                            "jsonrpc": "2.0",
                            "id": 6,
                            "method": "tools/call",
                            "params": {"name": "browser_pages", "arguments": {}},
                        },
                    )
                    self.assertEqual(dis_res["error"]["data"]["code"], "browser_disabled")

                    # Re-enable and close session revokes token cleanly.
                    enabled[0] = True
                    service.close_session(sid)
                    rev_res = _rpc_roundtrip(
                        proc,
                        {
                            "jsonrpc": "2.0",
                            "id": 7,
                            "method": "tools/call",
                            "params": {"name": "browser_pages", "arguments": {}},
                        },
                    )
                    self.assertEqual(rev_res["error"]["data"]["code"], "unauthorized")
                finally:
                    for pipe in (proc.stdin, proc.stdout, proc.stderr):
                        if pipe is not None and not pipe.closed:
                            pipe.close()
                    proc.wait(timeout=5)

            joined_logs = "\n".join(service.collected_logs())
            self.assertNotIn(token, joined_logs)
            self.assertNotIn("secret-tok-123", joined_logs)
        finally:
            service.stop()

    def test_full_takeover_barrier_notification_and_sanitized_handback(self) -> None:
        engine = InMemoryStubPageEngine(
            route_catalog={
                "https://portal.example.test/home": {
                    "title": "Portal Home",
                    "elements": [{"ref": "e1", "role": "link", "name": "Sign In"}],
                },
                "https://portal.example.test/login": {
                    "title": "Sign In - Portal",
                    "elements": [
                        {"ref": "e1", "role": "textbox", "name": "Username", "value": "alice"},
                        {"ref": "e2", "role": "textbox", "name": "Password", "input_type": "password", "value": "pw-secret-999"},
                    ],
                },
            }
        )
        sink = InMemoryNotificationSink()
        service = P13BrowserService(engine=engine, notification_sink=sink, settle_timeout_s=0.15)
        sid = "sess-barrier-1"
        open_res = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://portal.example.test/home"})
        page_id = open_res["structuredContent"]["page_id"]

        nav_res = service.dispatcher.call_tool(
            sid,
            "browser_navigate",
            {"page_id": page_id, "url": "https://portal.example.test/login"},
        )
        self.assertTrue(nav_res["structuredContent"]["takeover_required"])
        self.assertEqual(nav_res["structuredContent"]["reason"], "login")
        self.assertEqual(len(sink.active), 1)
        notif = next(iter(sink.active.values()))
        self.assertEqual(notif["type_id"], "browser-host.takeover-required")
        self.assertEqual(notif["dedupe_key"], f"browser-takeover:{sid}")
        self.assertEqual(notif["route_id"], "ai-workbench.sessions.open")
        self.assertEqual(notif["resource"], {"kind": "session", "id": sid})
        self.assertEqual(notif["params"], {"reason": "login"})

        # Enter human takeover and prove EVERY read/screenshot/write tool is blocked with user_takeover.
        service.control(sid, action="takeover", page_id=page_id)
        blocked_calls = [
            ("browser_snapshot", {"page_id": page_id}),
            ("browser_screenshot", {"page_id": page_id}),
            ("browser_scroll", {"page_id": page_id, "delta_y": 200}),
            ("browser_wait", {"page_id": page_id, "ms": 20}),
            ("browser_pages", {}),
            ("browser_click", {"page_id": page_id, "ref": "e1"}),
            ("browser_type", {"page_id": page_id, "ref": "e1", "text": "bob"}),
            ("browser_navigate", {"page_id": page_id, "action": "reload"}),
            ("browser_open", {"url": "https://portal.example.test/home"}),
            ("browser_close", {"page_id": page_id}),
            ("browser_unlisted_experimental_tool", {"page_id": page_id}),
        ]
        for tool_name, args in blocked_calls:
            res = service.dispatcher.call_tool(sid, tool_name, args)
            self.assertTrue(res["isError"], f"{tool_name} should be blocked during human_takeover")
            self.assertEqual(res["structuredContent"]["error"]["code"], "user_takeover")

        # Pure status query allowlist works during human_takeover; unlisted tool is fail-closed.
        status_lease = service.takeover.begin_tool_execution(sid, "browser_get_status", page_id=page_id)
        service.takeover.complete_tool_execution(sid, status_lease)
        with self.assertRaises(BrowserToolError) as unlisted_ctx:
            service.takeover.begin_tool_execution(sid, "browser_new_unregistered_action", page_id=page_id)
        self.assertEqual(unlisted_ctx.exception.code, "user_takeover")

        # Handback resolves notification idempotently and unlocks agent read/screenshot.
        service.control(sid, action="handback", note="Signed in; password=do-not-leak")
        self.assertEqual(len(sink.active), 0)

        shot_after = service.dispatcher.call_tool(sid, "browser_screenshot", {"page_id": page_id})
        self.assertFalse(shot_after["isError"])

        # Explicit browser_request_human_takeover blocks until handback and returns sanitized summary.
        holder: dict[str, object] = {}

        def _call_wait() -> None:
            holder["res"] = service.dispatcher.call_tool(
                sid,
                "browser_request_human_takeover",
                {"page_id": page_id, "reason": "captcha", "timeout_seconds": 5.0},
            )

        t = threading.Thread(target=_call_wait)
        t.start()
        deadline = time.monotonic() + 2.0
        while not service.takeover.snapshot_state(sid)["waiting_request"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(service.takeover.snapshot_state(sid)["waiting_request"])
        self.assertEqual(len(sink.active), 1)

        awaiting_status = service.takeover.begin_tool_execution(sid, "browser_takeover_status", page_id=page_id)
        service.takeover.complete_tool_execution(sid, awaiting_status)
        awaiting_unlisted = service.dispatcher.call_tool(sid, "browser_awaiting_unlisted_tool", {"page_id": page_id})
        self.assertTrue(awaiting_unlisted["isError"])
        self.assertEqual(awaiting_unlisted["structuredContent"]["error"]["code"], "user_takeover")

        service.control(sid, action="takeover", page_id=page_id)
        blocked_mid_wait = service.dispatcher.call_tool(sid, "browser_screenshot", {"page_id": page_id})
        self.assertEqual(blocked_mid_wait["structuredContent"]["error"]["code"], "user_takeover")

        service.control(sid, action="handback", note="Solved CAPTCHA; cookie=secret-cookie-val")
        t.join(timeout=3.0)
        res = holder["res"]
        self.assertIsInstance(res, dict)
        assert isinstance(res, dict)
        self.assertFalse(res["isError"])
        summary = res["structuredContent"]["summary"]
        serialized = json.dumps(summary)
        self.assertNotIn("pw-secret-999", serialized)
        self.assertNotIn("secret-cookie-val", serialized)
        self.assertEqual(len(sink.active), 0)

        # Validate PNG dimension helper sanity on oversize image.
        w, h = read_png_dimensions(encode_solid_png(100, 50))
        self.assertEqual((w, h), (100, 50))

    def test_auth_reject_inflight_preempt_cancel_timeout_and_http_control(self) -> None:
        from backend.main import _make_handler
        from backend.mcp_token_uds import _uds_roundtrip
        from http.server import ThreadingHTTPServer
        import urllib.request

        engine = InMemoryStubPageEngine()
        sink = InMemoryNotificationSink()
        service = P13BrowserService(engine=engine, notification_sink=sink, settle_timeout_s=0.1)
        sock_path = service.start_uds()
        try:
            sid = "sess-edge-1"
            aid = "agent-a"
            pid = "prof-a"
            token = service.token_store.issue(sid, aid, pid)

            bad_tok = _uds_roundtrip(sock_path, session_id=sid, agent_id=aid, profile_id=pid, token="wrong-token", method="ping")
            self.assertEqual(bad_tok["error"], "unauthorized")
            bad_aid = _uds_roundtrip(sock_path, session_id=sid, agent_id="other-agent", profile_id=pid, token=token, method="ping")
            self.assertEqual(bad_aid["error"], "unauthorized")

            open_res = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://example.test/work"})
            page_id = open_res["structuredContent"]["page_id"]

            # In-flight wait is aborted cleanly when human triggers takeover mid-flight.
            wait_box: dict[str, object] = {}

            def _wait_step() -> None:
                wait_box["res"] = service.dispatcher.call_tool(sid, "browser_wait", {"page_id": page_id, "ms": 3000})

            wt = threading.Thread(target=_wait_step)
            wt.start()
            time.sleep(0.05)
            service.control(sid, action="takeover", page_id=page_id)
            wt.join(timeout=2.0)
            wait_res = wait_box["res"]
            assert isinstance(wait_res, dict)
            self.assertTrue(wait_res["isError"])
            self.assertEqual(wait_res["structuredContent"]["error"]["code"], "user_takeover")
            service.control(sid, action="handback")

            # Explicit timeout returns structured retryable timeout error while preserving the awaiting_human barrier.
            to_res = service.dispatcher.call_tool(
                sid,
                "browser_request_human_takeover",
                {"page_id": page_id, "reason": "payment", "timeout_seconds": 0.08},
            )
            self.assertTrue(to_res["isError"])
            self.assertEqual(to_res["structuredContent"]["error"]["code"], "timeout")
            self.assertEqual(service.takeover.snapshot_state(sid)["state"], "awaiting_human")
            self.assertEqual(service.takeover.snapshot_state(sid)["reason"], "payment")
            self.assertEqual(len(sink.active), 1)
            blocked_after_to = service.dispatcher.call_tool(sid, "browser_screenshot", {"page_id": page_id})
            self.assertTrue(blocked_after_to["isError"])
            self.assertEqual(blocked_after_to["structuredContent"]["error"]["code"], "user_takeover")
            # Only explicit cancel_wait or handback may release the barrier and clear the notification.
            service.control(sid, action="cancel_wait")
            self.assertEqual(service.takeover.snapshot_state(sid)["state"], "agent_active")
            self.assertEqual(len(sink.active), 0)

            # Cancel wait path returns cancelled error and clears active notification.
            cancel_box: dict[str, object] = {}

            def _wait_cancel() -> None:
                cancel_box["res"] = service.dispatcher.call_tool(
                    sid,
                    "browser_request_human_takeover",
                    {"page_id": page_id, "reason": "login", "timeout_seconds": 5.0},
                )

            ct = threading.Thread(target=_wait_cancel)
            ct.start()
            deadline = time.monotonic() + 2.0
            while not service.takeover.snapshot_state(sid)["waiting_request"] and time.monotonic() < deadline:
                time.sleep(0.01)
            service.control(sid, action="cancel_wait")
            ct.join(timeout=2.0)
            cancel_res = cancel_box["res"]
            assert isinstance(cancel_res, dict)
            self.assertTrue(cancel_res["isError"])
            self.assertEqual(cancel_res["structuredContent"]["error"]["code"], "cancelled")
            self.assertEqual(len(sink.active), 0)

            # Local loopback HTTP server handles health + session control cleanly.
            server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(service))
            port = int(server.server_address[1])
            st = threading.Thread(target=server.serve_forever, daemon=True)
            st.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/plugins/browser-host/health", timeout=2) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], "ready")
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/plugins/browser-host/sessions/{sid}/control",
                    data=json.dumps({"action": "takeover"}).encode("utf-8"),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=2) as resp:
                    self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], "human_takeover")
            finally:
                server.shutdown()
                server.server_close()
                st.join(timeout=2.0)
        finally:
            service.stop()

    def test_request_takeover_nonblocking_default_clamps_wait_and_preserves_barrier(self) -> None:
        from unittest import mock

        tool_defs = {t["name"]: t for t in phase1_tool_definitions()}
        timeout_schema = tool_defs["browser_request_human_takeover"]["inputSchema"]["properties"]["timeout_seconds"]
        self.assertEqual(timeout_schema["default"], DEFAULT_TAKEOVER_WAIT_SECONDS)
        self.assertEqual(timeout_schema["minimum"], 0)
        self.assertEqual(timeout_schema["maximum"], MAX_TAKEOVER_WAIT_SECONDS)

        engine = InMemoryStubPageEngine()
        sink = InMemoryNotificationSink()
        service = P13BrowserService(engine=engine, notification_sink=sink, settle_timeout_s=0.1)
        sid = "sess-nonblock-1"
        try:
            open_res = service.dispatcher.call_tool(sid, "browser_open", {"url": "https://example.test/app"})
            page_id = open_res["structuredContent"]["page_id"]

            # Omitting timeout_seconds returns awaiting_human immediately without clearing the barrier.
            started = time.monotonic()
            req = service.dispatcher.call_tool(
                sid,
                "browser_request_human_takeover",
                {"page_id": page_id, "reason": "captcha"},
            )
            self.assertLess(time.monotonic() - started, 1.0)
            self.assertFalse(req["isError"])
            sc = req["structuredContent"]
            self.assertEqual(sc["status"], "awaiting_human")
            self.assertEqual(sc["state"], "awaiting_human")
            self.assertEqual(sc["reason"], "captcha")
            self.assertTrue(sc["takeover_required"])
            self.assertFalse(sc["waited"])
            self.assertEqual(sc["timeout_seconds"], 0.0)
            self.assertIn("handback", sc["next_action"])
            self.assertEqual(len(sink.active), 1)
            self.assertEqual(service.takeover.snapshot_state(sid)["state"], "awaiting_human")

            # Navigate, close, click, and snapshot stay blocked with user_takeover.
            for tool_name, args in (
                ("browser_navigate", {"page_id": page_id, "action": "reload"}),
                ("browser_close", {"page_id": page_id}),
                ("browser_click", {"page_id": page_id, "ref": "e1"}),
                ("browser_snapshot", {"page_id": page_id}),
            ):
                blocked = service.dispatcher.call_tool(sid, tool_name, args)
                self.assertTrue(blocked["isError"], f"{tool_name} must remain blocked")
                self.assertEqual(blocked["structuredContent"]["error"]["code"], "user_takeover")

            # Invalid timeout values fail closed with invalid_argument.
            for bad_timeout in (True, -1.0, "5", float("inf"), float("nan")):
                bad = service.dispatcher.call_tool(
                    sid,
                    "browser_request_human_takeover",
                    {"page_id": page_id, "reason": "captcha", "timeout_seconds": bad_timeout},
                )
                self.assertTrue(bad["isError"])
                self.assertEqual(bad["structuredContent"]["error"]["code"], "invalid_argument")

            # Calling non-blocking takeover while already in human_takeover preserves human_takeover state.
            service.control(sid, action="takeover", page_id=page_id)
            keep = service.dispatcher.call_tool(
                sid,
                "browser_request_human_takeover",
                {"page_id": page_id, "reason": "captcha", "timeout_seconds": 0},
            )
            self.assertFalse(keep["isError"])
            self.assertEqual(keep["structuredContent"]["state"], "human_takeover")
            self.assertEqual(service.takeover.snapshot_state(sid)["state"], "human_takeover")

            # Handback resolves the notification and restores agent operations.
            service.control(sid, action="handback", note="ready")
            self.assertEqual(len(sink.active), 0)
            after_hb = service.dispatcher.call_tool(sid, "browser_snapshot", {"page_id": page_id})
            self.assertFalse(after_hb["isError"])

            # Oversized explicit timeout is clamped to MAX_TAKEOVER_WAIT_SECONDS.
            observed: list[float] = []

            def _fake_wait(_sid: str, *, timeout_seconds: float = 0.0, waiter: object = None) -> tuple[str, str | None]:
                observed.append(timeout_seconds)
                if waiter is not None:
                    service.takeover.release_handback_waiter(_sid, waiter)  # type: ignore[arg-type]
                return "handed_back", "ok"

            with mock.patch.object(service.takeover, "await_human_handback", side_effect=_fake_wait):
                clamped_res = service.dispatcher.call_tool(
                    sid,
                    "browser_request_human_takeover",
                    {"page_id": page_id, "reason": "login", "timeout_seconds": 300.0},
                )
            self.assertFalse(clamped_res["isError"])
            self.assertEqual(observed, [MAX_TAKEOVER_WAIT_SECONDS])
            service.control(sid, action="handback")

            # Direct TakeoverStateMachine.await_human_handback default is non-blocking.
            sm = TakeoverStateMachine()
            sm.trigger_awaiting_human("sm-s1", reason="payment")
            self.assertEqual(sm.await_human_handback("sm-s1"), ("awaiting_human", None))
            self.assertEqual(sm.snapshot_state("sm-s1")["state"], "awaiting_human")
        finally:
            service.stop()


if __name__ == "__main__":
    unittest.main()
