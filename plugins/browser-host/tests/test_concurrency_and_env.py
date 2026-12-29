"""Concurrency, lock-free I/O, counted barrier, and SOIADECK_PLUGIN_* env tests for browser-host."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.browser_engine import BrowserEngine
from backend.mcp_token_uds import pop_bridge_token
from backend.takeover_notifications import DaemonHttpNotificationSink, TakeoverNotificationBridge
from backend.takeover_state import TakeoverStateMachine


class _BlockingSink:
    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls: list[tuple[str, str]] = []

    def emit(self, intent: dict) -> None:
        sid = str(intent["resource"]["id"])
        self.calls.append(("emit", sid))
        if sid == "slow":
            self.entered.set()
            self.release.wait(timeout=5.0)

    def resolve(self, dedupe_key: str, *, resolution: str) -> None:
        self.calls.append(("resolve", dedupe_key))


class TestBrowserHostConcurrencyAndEnv(unittest.TestCase):
    def test_await_human_handback_counted_barrier_concurrent_waiters(self) -> None:
        sm = TakeoverStateMachine()
        sm.trigger_awaiting_human("s1", reason="login")
        results: list[tuple[str, str | None]] = []
        lock = threading.Lock()
        started = [threading.Event(), threading.Event()]

        def waiter(idx: int) -> None:
            started[idx].set()
            res = sm.await_human_handback("s1", timeout_seconds=5.0)
            with lock:
                results.append(res)

        t1 = threading.Thread(target=waiter, args=(0,))
        t2 = threading.Thread(target=waiter, args=(1,))
        t1.start()
        t2.start()
        started[0].wait(2.0)
        started[1].wait(2.0)

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if sm.snapshot_state("s1")["waiting_count"] == 2:
                break
            time.sleep(0.01)
        self.assertEqual(sm.snapshot_state("s1")["waiting_count"], 2)
        self.assertTrue(sm.snapshot_state("s1")["waiting_request"])

        sm.handback("s1", note="done-all")
        t1.join(timeout=3.0)
        t2.join(timeout=3.0)
        self.assertEqual(len(results), 2)
        self.assertEqual(results, [("handed_back", "done-all"), ("handed_back", "done-all")])
        self.assertEqual(sm.snapshot_state("s1")["waiting_count"], 0)
        self.assertFalse(sm.snapshot_state("s1")["waiting_request"])

    def test_notification_bridge_does_not_hold_lock_during_sink_io(self) -> None:
        sink = _BlockingSink()
        bridge = TakeoverNotificationBridge(sink=sink)
        slow_thread = threading.Thread(
            target=lambda: bridge.emit_takeover_required("slow", reason="login")
        )
        slow_thread.start()
        self.assertTrue(sink.entered.wait(timeout=2.0))

        # Both logs inspection and a separate session's emit must proceed immediately.
        fast_done = threading.Event()

        def emit_fast() -> None:
            bridge.emit_takeover_required("fast", reason="captcha")
            _ = bridge.logs
            fast_done.set()

        fast_thread = threading.Thread(target=emit_fast)
        fast_thread.start()
        self.assertTrue(fast_done.wait(timeout=1.0), "bridge held lock across slow sink.emit()")
        fast_thread.join(timeout=1.0)
        sink.release.set()
        slow_thread.join(timeout=2.0)
        self.assertEqual(bridge.emit_takeover_required("slow", reason="login"), False)

    def test_engine_start_does_not_block_health_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = BrowserEngine(data_root=Path(tmp))
            entered = threading.Event()
            release = threading.Event()

            def slow_discover(**_kwargs):
                entered.set()
                release.wait(timeout=5.0)
                raise RuntimeError("stop-probe")

            with mock.patch("backend.browser_engine.discover_compatible_chromium", side_effect=slow_discover):
                start_err: list[BaseException] = []

                def run_start() -> None:
                    try:
                        engine.start()
                    except BaseException as exc:  # noqa: BLE001
                        start_err.append(exc)

                t = threading.Thread(target=run_start)
                t.start()
                self.assertTrue(entered.wait(timeout=2.0))
                t0 = time.monotonic()
                status = engine.health_status()
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 0.5)
                self.assertEqual(status["state"], "idle")
                release.set()
                t.join(timeout=3.0)
                self.assertTrue(start_err)

    def test_pop_bridge_token_prefers_plugin_prefix_with_legacy_fallback(self) -> None:
        old_env = dict(os.environ)
        try:
            os.environ["SOIADECK_PLUGIN_BROWSER_MCP_TOKEN"] = "new-tok"
            os.environ["SOIADECK_BROWSER_MCP_TOKEN"] = "old-tok"
            os.environ["SOIADECK_PLUGIN_OTHER"] = "purge-me"
            self.assertEqual(pop_bridge_token(), "new-tok")
            self.assertNotIn("SOIADECK_PLUGIN_BROWSER_MCP_TOKEN", os.environ)
            self.assertNotIn("SOIADECK_BROWSER_MCP_TOKEN", os.environ)
            self.assertNotIn("SOIADECK_PLUGIN_OTHER", os.environ)

            os.environ["SOIADECK_BROWSER_MCP_TOKEN"] = "legacy-only"
            self.assertEqual(pop_bridge_token(), "legacy-only")
            self.assertNotIn("SOIADECK_BROWSER_MCP_TOKEN", os.environ)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def test_notification_sink_env_prefers_plugin_prefix(self) -> None:
        env = {
            "SOIADECK_PLUGIN_NOTIFY_EMIT_URL": "http://127.0.0.1:21001/emit",
            "SOIADECK_NOTIFY_EMIT_URL": "http://127.0.0.1:21002/emit",
            "SOIADECK_PLUGIN_NOTIFY_TOKEN": "tok-new",
            "SOIADECK_NOTIFY_TOKEN": "tok-old",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            sink = DaemonHttpNotificationSink.from_env(fail_open=True)
            assert sink is not None
            self.assertEqual(sink._emit_url, "http://127.0.0.1:21001/emit")
            self.assertEqual(sink._token, "tok-new")


if __name__ == "__main__":
    unittest.main()
