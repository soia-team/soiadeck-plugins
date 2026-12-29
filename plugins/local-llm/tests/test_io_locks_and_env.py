"""Lock-free TCP snapshot, monotonic cache TTLs, and SOIADECK_PLUGIN_LLM_* env tests."""

from __future__ import annotations

from pathlib import Path
import sys
import threading
import time
import unittest
from unittest import mock

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend import runtime_context
from backend.adapters import market_http
from backend.host import commands, hardware


class TestLocalLlmIoLocksAndEnv(unittest.TestCase):
    def test_tcp_snapshot_probe_runs_outside_lock_and_uses_monotonic_ttl(self) -> None:
        snap = commands.TcpSnapshot()
        entered = threading.Event()
        release = threading.Event()
        calls = 0

        def fake_probe() -> dict:
            nonlocal calls
            calls += 1
            if calls == 1:
                entered.set()
                release.wait(timeout=5.0)
            return {"ts": 100.0, "listen": {"8080": [123]}, "established": {}, "error": None}

        with mock.patch.object(commands, "_probe_tcp", side_effect=fake_probe):
            t1 = threading.Thread(target=lambda: snap.read(force=True))
            t1.start()
            self.assertTrue(entered.wait(timeout=2.0))
            # Lock must not be held while _probe_tcp() runs.
            acquired = snap._lock.acquire(blocking=False)
            self.assertTrue(acquired, "TcpSnapshot held _lock during _probe_tcp()")
            if acquired:
                snap._lock.release()
            release.set()
            t1.join(timeout=2.0)

            with mock.patch.object(commands.time, "monotonic", return_value=snap._last_mono + 0.1):
                cached = snap.read(force=False)
            self.assertEqual(calls, 1)
            self.assertEqual(cached["listen"], {"8080": [123]})

    def test_du_size_uses_monotonic_clock(self) -> None:
        hardware._du_cache.clear()
        with (
            mock.patch.object(hardware, "run", return_value="10\t/tmp/demo") as run_mock,
            mock.patch.object(hardware.time, "monotonic", side_effect=[100.0, 100.0, 110.0]),
            mock.patch.object(hardware.time, "time", side_effect=[1000.0, 5000.0]),
        ):
            self.assertEqual(hardware.du_size("/tmp/demo")[1], 10 * 1024)
            self.assertEqual(hardware.du_size("/tmp/demo")[1], 10 * 1024)
        self.assertEqual(run_mock.call_count, 1)

    def test_market_http_prefers_plugin_env_prefix_with_legacy_fallback(self) -> None:
        prev = runtime_context._current
        try:
            ctx = runtime_context.RuntimeContext(
                {
                    "PLUGIN_VERSION": "0.1.3",
                    "PLUGIN_LOCAL_MODELS_CONTEXT": (
                        '{"schema":"soiadeck.local-models-context/1","user_home":"/tmp/u","models_dirs":[],"env":'
                        '{"SOIADECK_PLUGIN_LLM_HF_BASE":"http://127.0.0.1:9001",'
                        '"SOIADECK_LLM_HF_BASE":"http://127.0.0.1:9002",'
                        '"SOIADECK_LLM_MODELSCOPE_BASE":"http://127.0.0.1:9003"}}'
                    ),
                }
            )
            runtime_context.install(ctx)
            self.assertEqual(market_http.hf_base_url(), "http://127.0.0.1:9001")
            self.assertEqual(market_http.modelscope_base_url(), "http://127.0.0.1:9003")
        finally:
            runtime_context._current = prev


if __name__ == "__main__":
    unittest.main()
