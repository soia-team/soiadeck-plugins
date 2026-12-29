"""Lock-free GeoIP MMDB loading and monotonic throughput clock tests for local-network."""

from __future__ import annotations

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

from backend.geoip import GeoIpLookup
from backend.service import NetworkRuntimeService


class _FakeRunner:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, cmd, *, timeout: float = 10.0) -> str:
        del timeout
        self.calls += 1
        if "route" in cmd[0]:
            return "   interface: en0\n"
        if "netstat" in cmd[0]:
            in_b = 1000 * self.calls
            out_b = 500 * self.calls
            return f"en0 1500 <Link#1> aa:bb:cc 10 0 {in_b} 10 0 {out_b} 0\n"
        return ""

    def run_rc(self, cmd, *, timeout: float = 10.0) -> tuple[int, str]:
        del cmd, timeout
        return 0, ""


class TestLocalNetworkGeoIpAndClock(unittest.TestCase):
    def test_geoip_load_does_not_hold_lock_and_drops_stale_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mmdb_a = Path(tmp) / "a.mmdb"
            mmdb_b = Path(tmp) / "b.mmdb"
            mmdb_a.write_bytes(b"placeholder")
            mmdb_b.write_bytes(b"placeholder")
            lookup = GeoIpLookup()
            lookup.configure(str(mmdb_a))

            entered = threading.Event()
            release = threading.Event()

            class FakeReader:
                def __init__(self, path: str) -> None:
                    self.path = path
                    if path == str(mmdb_a):
                        entered.set()
                        release.wait(timeout=5.0)

                def info(self) -> dict:
                    return {"database_type": self.path}

            with mock.patch("backend.geoip.GeoIpReader", side_effect=FakeReader):
                t = threading.Thread(target=lookup.ready)
                t.start()
                self.assertTrue(entered.wait(timeout=2.0))

                # Reconfiguring must not block behind the slow MMDB read.
                t0 = time.monotonic()
                lookup.configure(str(mmdb_b))
                self.assertLess(time.monotonic() - t0, 0.5)

                release.set()
                t.join(timeout=2.0)

                status = lookup.status()
                self.assertTrue(status["ready"])
                self.assertEqual(status["database_type"], str(mmdb_b))

    def test_service_sample_uses_monotonic_clock_for_rate_delta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svc = NetworkRuntimeService(
                data_dir=root / "data",
                config_dir=root / "config",
                runner=_FakeRunner(),
            )
            try:
                with (
                    mock.patch("backend.service.time.time", side_effect=[1000.0, 900.0]),
                    mock.patch("backend.service.time.monotonic", side_effect=[10.0, 12.0]),
                ):
                    svc._sample()
                    svc._sample()
                snap = svc.network()
                self.assertEqual(snap["samples"], 2)
                # Even though wall clock jumped backward (1000 -> 900), monotonic dt=2s yields non-zero rate.
                self.assertGreater(snap["current"]["down_kbps"], 0.0)
            finally:
                svc.close()


if __name__ == "__main__":
    unittest.main()
