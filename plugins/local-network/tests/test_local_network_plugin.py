"""Standalone verification checks for the local-network subprocess plugin."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from backend.command_runner import CommandRunner  # noqa: E402
from backend.service import NetworkRuntimeService  # noqa: E402


class _FakeRunner(CommandRunner):
    def __init__(self) -> None:
        self._bytes_in = 1000
        self._bytes_out = 500

    def run_rc(self, cmd, *, timeout: float = 10.0) -> tuple[int, str]:
        prog = cmd[0]
        if prog == "route":
            return 0, "   interface: en0\n"
        if prog == "netstat":
            self._bytes_in += 2500
            self._bytes_out += 1250
            return 0, (
                "Name Mtu Network Address Ipkts Ierrs Ibytes Opkts Oerrs Obytes Coll\n"
                f"en0 1500 <Link#4> aa:bb:cc:dd:ee:ff 10 0 {self._bytes_in} 5 0 {self._bytes_out} 0\n"
            )
        if prog == "curl":
            return 0, "200 0.042\n"
        if prog == "/usr/bin/nettop":
            return 0, (
                "SampleApp.123,en0,Established,0,0,\n"
                "tcp4 192.168.1.2:50000<->1.1.1.1:443,en0,Established,1200,400,\n"
            )
        if prog == "/bin/ps":
            return 0, "123 /Applications/SampleApp.app/Contents/MacOS/SampleApp\n"
        return 1, "unsupported"

    def run(self, cmd, *, timeout: float = 10.0) -> str:
        rc, out = self.run_rc(cmd, timeout=timeout)
        if rc != 0:
            raise RuntimeError(out)
        return out


class LocalNetworkPluginTest(unittest.TestCase):
    def test_manifest_boundaries(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["plugin_id"], "local-network")
        self.assertEqual(manifest["runtime"], "subprocess")
        self.assertLessEqual(manifest["memory_limit_mb"], 512)
        self.assertNotIn("databases", manifest.get("storage", {}))
        for iface in manifest["interfaces"]:
            self.assertEqual(iface.get("ingress"), "local")
            self.assertNotEqual(iface.get("remote_access"), True)
            self.assertTrue(iface["path"].startswith("/api/plugins/local-network/"))

    def test_sampling_probe_apps_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "data"
            config_dir = root / "config"
            data_dir.mkdir()
            config_dir.mkdir()
            (config_dir / "config.json").write_text(
                json.dumps({"proxy_cidrs": "198.18.0.0/15", "geoip_mmdb_path": "off"}),
                encoding="utf-8",
            )
            svc = NetworkRuntimeService(
                data_dir=data_dir,
                config_dir=config_dir,
                plugin_version="0.1.0",
                runner=_FakeRunner(),
            )
            initial = svc.network(refresh=False)
            self.assertEqual(initial["samples"], 0)
            self.assertEqual(initial["error"], "local-network.sampling_pending")

            first = svc.network(refresh=True)
            self.assertEqual(first["samples"], 1)
            self.assertEqual(first["interface"], "en0")
            second = svc.network(refresh=True)
            self.assertEqual(second["samples"], 2)

            probe = svc.probe()
            self.assertGreaterEqual(len(probe["targets"]), 1)
            self.assertTrue(all(t["ok"] for t in probe["targets"]))

            apps = svc.apps(refresh=True)
            self.assertEqual(apps["geoip"]["ready"], False)
            self.assertTrue(apps["db"])

            hist = svc.history_network(hours=24)
            self.assertEqual(hist["count"], 2)

            app_hist = svc.apps_history(days=7)
            self.assertTrue(app_hist["db"])

    def test_command_allowlist_blocks_unknown(self) -> None:
        runner = CommandRunner()
        with self.assertRaises(ValueError):
            runner.run(["sh", "-c", "echo blocked"])


if __name__ == "__main__":
    unittest.main()
