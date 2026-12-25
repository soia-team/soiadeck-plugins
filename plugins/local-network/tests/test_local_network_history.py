"""History storage: legacy data, damaged files, coverage, bucketing and retention."""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from backend.history import MAX_DAY_FILE_BYTES, RETENTION_DAYS, SampleHistory  # noqa: E402
from backend.storage import NetworkStateStore  # noqa: E402

# Aligned to a half-hour boundary so bucket edges are predictable.
NOW = 1_800_000_000.0


def _clock() -> float:
    return NOW


class HistoryTest(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.state = self.data / "state"
        self.state.mkdir()

    def test_legacy_sample_file_is_readable_and_left_alone(self) -> None:
        legacy = self.state / "samples.json"
        rows = [{"ts": NOW - 600 + i * 5, "iface": "en0", "down_kbps": 100, "up_kbps": 10} for i in range(4)]
        legacy.write_text(json.dumps(rows), encoding="utf-8")
        result = SampleHistory(self.state, _clock).query(1)
        self.assertEqual(result["samples"], 4)
        self.assertEqual(result["avg_down_kbps"], 100.0)
        self.assertEqual(json.loads(legacy.read_text(encoding="utf-8")), rows)

    def test_damaged_files_do_not_crash_and_later_rows_survive(self) -> None:
        (self.state / "samples.json").write_text("{not json", encoding="utf-8")
        (self.state / "probes.json").write_text("[{", encoding="utf-8")
        (self.state / "app_flows.json").write_bytes(b"\xff\xfe")
        history = self.state / "history"
        history.mkdir()
        day = time.strftime("%Y-%m-%d", time.localtime(NOW - 120))
        torn = history / f"minute-{day}.jsonl"
        torn.write_bytes(b'[1799999880,"en0",1,5,5,1,1]\n\xff\n[null]\n[17999')
        store = SampleHistory(self.state, _clock)
        self.assertEqual(store.query(1)["samples"], 1)
        store.add(NOW - 60, "en0", 7.0, 2.0)
        store.flush()
        self.assertEqual(SampleHistory(self.state, _clock).query(1)["samples"], 2)
        full = NetworkStateStore(self.data)
        self.assertIsNone(full.latest_probe())
        self.assertEqual(full.app_history(days=7)["days"], [])
        self.assertTrue((self.state / "probes.json.corrupt").is_file())

    def test_short_coverage_reports_its_start_without_zero_filling(self) -> None:
        store = SampleHistory(self.state, _clock)
        for i in range(12):
            store.add(NOW - 60 + i * 5, "en0", 50.0, 5.0)
        result = store.query(24)
        self.assertEqual(result["oldest_ts"], int(NOW - 60))
        self.assertEqual(result["collected_since"], int(NOW - 60))
        self.assertGreater(result["oldest_ts"] - result["from_ts"], 23 * 3600)
        self.assertEqual(len(result["points"]), 1)
        self.assertEqual(result["retention_days"], RETENTION_DAYS)

    def test_values_stay_consistent_across_buckets_and_restart(self) -> None:
        store = SampleHistory(self.state, _clock)
        start = NOW - 1200
        for i in range(120):
            store.add(start + i * 5, "en0", float(i), 1.0)
        for hours in (1, 6, 24, 168):
            with self.subTest(hours=hours):
                result = store.query(hours)
                self.assertEqual(result["samples"], 120)
                self.assertEqual(sum(p["n"] for p in result["points"]), 120)
                self.assertEqual(result["avg_down_kbps"], 59.5)
                self.assertEqual(result["peak_down_kbps"], 119.0)
                weighted = sum(p["down_avg"] * p["n"] for p in result["points"]) / 120
                self.assertAlmostEqual(weighted, 59.5, delta=0.1)
        store.flush()
        reloaded = SampleHistory(self.state, _clock).query(168)
        self.assertEqual((reloaded["samples"], reloaded["avg_down_kbps"]), (120, 59.5))

    def test_a_gap_is_not_mistaken_for_the_start_of_collection(self) -> None:
        store = SampleHistory(self.state, _clock)
        store.add(NOW - 3 * 86400, "en0", 1.0, 1.0)
        store.add(NOW - 60, "en0", 1.0, 1.0)
        result = store.query(24)
        self.assertEqual(result["oldest_ts"], int(NOW - 60))
        self.assertLess(result["collected_since"], result["from_ts"])

    def test_full_day_file_is_reported_once(self) -> None:
        history = self.state / "history"
        history.mkdir()
        day = time.strftime("%Y-%m-%d", time.localtime(NOW))
        (history / f"minute-{day}.jsonl").write_bytes(b"x" * MAX_DAY_FILE_BYTES + b"\n")
        store = SampleHistory(self.state, _clock)
        with self.assertLogs("local_network.history", "WARNING") as logs:
            for offset in (0, 60, 120, 180):
                store.add(NOW + offset, "en0", 1.0, 1.0)
        self.assertEqual(sum("file_full" in line for line in logs.output), 1)

    def test_data_past_retention_is_removed(self) -> None:
        old = NOW - (RETENTION_DAYS + 2) * 86400
        first = SampleHistory(self.state, lambda: old)
        first.add(old, "en0", 1.0, 1.0)
        first.flush()
        self.assertEqual(len(list((self.state / "history").glob("minute-*.jsonl"))), 1)
        (self.state / "samples.json").write_text(
            json.dumps([{"ts": old, "iface": "en0", "down_kbps": 1, "up_kbps": 1}]), encoding="utf-8"
        )
        SampleHistory(self.state, _clock)
        self.assertEqual(list((self.state / "history").glob("minute-*.jsonl")), [])
        self.assertFalse((self.state / "samples.json").exists())

    def test_probe_and_app_history_shapes(self) -> None:
        store = NetworkStateStore(self.data)
        now = time.time()
        ok = {"name": "A", "url": "https://a.example", "ok": True, "ms": 40, "http_status": 200, "error": None}
        bad = {"name": "B", "url": "https://b.example", "ok": False, "ms": None, "http_status": None, "error": "timeout"}
        store.record_probes(now - (RETENTION_DAYS + 1) * 86400, [ok])
        store.record_probes(now, [ok, {**ok, "ms": 60}, bad])
        result = store.history_network(hours=24)
        self.assertEqual((result["probe_total"], result["probe_fail_total"]), (3, 1))
        self.assertEqual(result["probe_failures"][0]["url"], "https://b.example")
        self.assertEqual((result["latency_avg_ms"], result["latency_jitter_ms"]), (50, 10.0))
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        row = {"day": day, "app": "curl", "link": "wan", "region": "cn", "bytes_in": 7, "bytes_out": 3}
        store.add_app_traffic([row, {**row, "link": "proxy", "region": ""}])
        history = store.app_history(days=7)
        self.assertEqual(history["since"], day)
        self.assertEqual([d["day"] for d in history["days"]], [day])
        self.assertEqual((history["days"][0]["wan_total"], history["days"][0]["cn"]), (10, 10))
        self.assertEqual(history["days"][0]["proxy_total"], 10)
        store.flush()
        self.assertEqual(NetworkStateStore(self.data).app_history(days=7)["apps"][0]["wan_total"], 10)

    @unittest.skipIf(os.name == "nt", "POSIX signals")
    def test_stop_signal_flushes_while_a_sample_is_stuck(self) -> None:
        stuck = self.data / "stuck"
        env = {**os.environ, "PLUGIN_DATA_DIR": str(self.data), "PLUGIN_BIND_PORT": "0", "PLUGIN_PROXY_TOKEN": "t"}
        env.pop("PLUGIN_PORT_FILE", None)
        process = subprocess.Popen(
            [sys.executable, "-c", STUCK_PLUGIN, str(PLUGIN_ROOT), str(stuck)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        deadline = time.monotonic() + 10
        while not stuck.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(stuck.exists(), "the sampler never reached the blocked round")
        self.assertFalse((self.state / "app_flows.json").exists())
        stopped_at = time.monotonic()
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=2), 0)
        self.assertLess(time.monotonic() - stopped_at, 2)
        rows = json.loads((self.state / "app_flows.json").read_text(encoding="utf-8"))
        self.assertEqual([row["bytes_in"] for row in rows.values()], [500])


STUCK_PLUGIN = """
import pathlib, sys, time
sys.path.insert(0, sys.argv[1])
from backend import main, service

class Runner:
    rounds = 0

    def run_rc(self, cmd, *, timeout=10.0):
        if cmd[0] != "/usr/bin/nettop":
            return 1, ""
        Runner.rounds += 1
        if Runner.rounds > 2:
            pathlib.Path(sys.argv[2]).touch()
            time.sleep(60)
        total = 500 * Runner.rounds
        return 0, "app.1,en0,Established,0,0,\\n" + f"tcp4 10.0.0.2:5<->1.1.1.1:443,en0,Established,{total},{total},\\n"

service.CommandRunner = Runner
service.APPS_INTERVAL = 0.1
raise SystemExit(main.main())
"""


if __name__ == "__main__":
    unittest.main()
