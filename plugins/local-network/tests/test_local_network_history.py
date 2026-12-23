"""History storage: legacy data, damaged files, coverage, bucketing and retention."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from backend.history import RETENTION_DAYS, SampleHistory  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
