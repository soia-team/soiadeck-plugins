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

    def test_tcp_snapshot_single_flight_coalesces_concurrent_callers(self) -> None:
        for force in (False, True):
            with self.subTest(force=force):
                snap = commands.TcpSnapshot()
                started = threading.Event()
                release = threading.Event()
                calls = 0
                lock = threading.Lock()

                def fake_probe() -> dict:
                    nonlocal calls
                    with lock:
                        calls += 1
                    started.set()
                    release.wait(timeout=5.0)
                    return {"ts": 200.0, "listen": {"9090": [456]}, "established": {}, "error": None}

                results: list[dict] = []
                errors: list[BaseException] = []
                barrier = threading.Barrier(20)

                def worker() -> None:
                    try:
                        barrier.wait(timeout=5.0)
                        results.append(snap.read(force=force))
                    except BaseException as exc:  # noqa: BLE001
                        errors.append(exc)

                with mock.patch.object(commands, "_probe_tcp", side_effect=fake_probe):
                    threads = [threading.Thread(target=worker) for _ in range(20)]
                    for t in threads:
                        t.start()
                    self.assertTrue(started.wait(timeout=5.0))
                    time.sleep(0.05)
                    acquired = snap._lock.acquire(blocking=False)
                    self.assertTrue(acquired, "TcpSnapshot held _lock during single-flight probe")
                    if acquired:
                        snap._lock.release()
                    release.set()
                    for t in threads:
                        t.join(timeout=5.0)

                self.assertEqual(errors, [])
                self.assertEqual(calls, 1)
                self.assertEqual(len(results), 20)
                self.assertTrue(all(item["listen"] == {"9090": [456]} for item in results))

    def test_tcp_snapshot_single_flight_clears_after_probe_error(self) -> None:
        snap = commands.TcpSnapshot()
        entered = threading.Event()
        release = threading.Event()
        attempts = 0

        def flaky_probe() -> dict:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                entered.set()
                release.wait(timeout=5.0)
                raise RuntimeError("boom")
            return {"ts": 300.0, "listen": {"7070": [789]}, "established": {}, "error": None}

        errors: list[BaseException] = []
        with mock.patch.object(commands, "_probe_tcp", side_effect=flaky_probe):
            def run_one() -> None:
                try:
                    snap.read(force=False)
                except BaseException as exc:  # noqa: BLE001
                    errors.append(exc)

            t1 = threading.Thread(target=run_one)
            t2 = threading.Thread(target=run_one)
            t1.start()
            self.assertTrue(entered.wait(timeout=5.0))
            t2.start()
            time.sleep(0.05)
            release.set()
            t1.join(timeout=5.0)
            t2.join(timeout=5.0)
            self.assertEqual(len(errors), 2)
            self.assertTrue(all(isinstance(err, RuntimeError) for err in errors))
            recovered = snap.read(force=False)
        self.assertEqual(attempts, 2)
        self.assertEqual(recovered["listen"], {"7070": [789]})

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
