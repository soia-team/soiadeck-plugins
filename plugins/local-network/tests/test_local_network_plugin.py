"""Standalone verification checks for the local-network subprocess plugin."""

from __future__ import annotations

import http.client
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import threading
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from backend.command_runner import CommandRunner  # noqa: E402
from backend.geoip import GeoIpLookup, GeoIpReader, _Decoder  # noqa: E402
from backend.main import (  # noqa: E402
    _make_handler,
    _validate_bind_host,
    _write_port_file_atomic,
)
from backend.service import NetworkRuntimeService  # noqa: E402


class _FakeRunner(CommandRunner):
    def __init__(self) -> None:
        self._bytes_in = 1000
        self._bytes_out = 500

    def run_rc(self, cmd, *, timeout: float = 10.0) -> tuple[int, str]:
        prog = cmd[0] if cmd[0] in ("/usr/bin/nettop", "/bin/ps") else os.path.basename(cmd[0])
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
        by_path = {iface["path"]: iface for iface in manifest["interfaces"]}
        for iface in manifest["interfaces"]:
            self.assertEqual(iface.get("ingress"), "local")
            self.assertNotEqual(iface.get("remote_access"), True)
            self.assertTrue(iface["path"].startswith("/api/plugins/local-network/"))
        self.assertEqual(
            by_path["/api/plugins/local-network/network/apps/history"]["authentication"],
            "local_credential",
        )
        self.assertEqual(
            by_path["/api/plugins/local-network/history/network"]["authentication"],
            "local_credential",
        )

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
            self.assertEqual(hist["samples"], 2)

            app_hist = svc.apps_history(days=7)
            self.assertTrue(app_hist["db"])

    def test_command_allowlist_blocks_unknown(self) -> None:
        runner = CommandRunner()
        with self.assertRaises(ValueError):
            runner.run(["sh", "-c", "echo blocked"])

    def test_bind_host_and_port_file_hardening(self) -> None:
        self.assertEqual(_validate_bind_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(_validate_bind_host("::1"), "::1")
        with self.assertRaises(ValueError):
            _validate_bind_host("0.0.0.0")
        with self.assertRaises(ValueError):
            _validate_bind_host("localhost")
        with tempfile.TemporaryDirectory() as tmp:
            port_file = Path(tmp) / "runtime" / "plugin.port"
            _write_port_file_atomic(port_file, 25123)
            mode = stat.S_IMODE(os.lstat(port_file).st_mode)
            self.assertEqual(mode, 0o600)
            self.assertEqual(json.loads(port_file.read_text(encoding="utf-8")), {"port": 25123})

    def test_http_handler_negative_controls(self) -> None:
        token = "unit-proxy-token-secret"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            svc = NetworkRuntimeService(
                data_dir=root / "data",
                config_dir=root / "config",
                plugin_version="0.1.0",
                runner=_FakeRunner(),
            )
            server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(svc, token))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = int(server.server_address[1])
            try:
                def raw_request(method: str, path: str, headers: list[tuple[str, str]], body: bytes = b"") -> int:
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.putrequest(method, path)
                    for name, value in headers:
                        conn.putheader(name, value)
                    conn.endheaders(body)
                    resp = conn.getresponse()
                    resp.read()
                    status = int(resp.status)
                    conn.close()
                    return status

                # Duplicate proxy token header must be rejected.
                self.assertEqual(
                    raw_request(
                        "GET",
                        "/_internal/health",
                        [("X-SoiaDeck-Proxy-Token", token), ("X-SoiaDeck-Proxy-Token", token)],
                    ),
                    403,
                )
                # Oversized Content-Length must return 413 instead of truncating.
                self.assertEqual(
                    raw_request(
                        "POST",
                        "/_internal/config",
                        [("X-SoiaDeck-Proxy-Token", token), ("Content-Length", "65537")],
                        b"x" * 16,
                    ),
                    413,
                )
                # Malformed, negative, duplicate Content-Length, and Transfer-Encoding must return 400.
                for bad_headers in (
                    [("Content-Length", "not-a-number")],
                    [("Content-Length", "-1")],
                    [("Content-Length", "0"), ("Content-Length", "0")],
                    [("Transfer-Encoding", "chunked")],
                ):
                    self.assertEqual(
                        raw_request(
                            "POST",
                            "/_internal/config",
                            [("X-SoiaDeck-Proxy-Token", token), *bad_headers],
                        ),
                        400,
                    )
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)

    def test_geoip_rejects_symlink_and_handles_corrupt_mmdb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            real_file = root / "real.mmdb"
            real_file.write_bytes(b"not-a-real-mmdb")
            symlink_file = root / "link.mmdb"
            symlink_file.symlink_to(real_file)

            lookup = GeoIpLookup()
            lookup.configure(str(symlink_file))
            self.assertFalse(lookup.ready())
            self.assertEqual(lookup.country("8.8.8.8"), (None, None))

            # Pointer self-loop (0x20 0x00) must stop cleanly at max recursion depth.
            loop_decoder = _Decoder(bytes([0x20, 0x00]), 0, max_depth=8)
            with self.assertRaises(ValueError):
                loop_decoder.decode(0)

            with self.assertRaises(ValueError):
                GeoIpReader(str(symlink_file))

    def test_command_runner_strips_proxy_token_from_child_env(self) -> None:
        from backend.command_runner import _sanitized_child_env

        old_proxy = os.environ.get("PLUGIN_PROXY_TOKEN")
        old_soia = os.environ.get("SOIADECK_SECRET")
        os.environ["PLUGIN_PROXY_TOKEN"] = "secret-proxy-token"
        os.environ["SOIADECK_SECRET"] = "secret-host-val"
        try:
            env = _sanitized_child_env()
            self.assertNotIn("PLUGIN_PROXY_TOKEN", env)
            self.assertNotIn("SOIADECK_SECRET", env)
        finally:
            if old_proxy is None:
                os.environ.pop("PLUGIN_PROXY_TOKEN", None)
            else:
                os.environ["PLUGIN_PROXY_TOKEN"] = old_proxy
            if old_soia is None:
                os.environ.pop("SOIADECK_SECRET", None)
            else:
                os.environ["SOIADECK_SECRET"] = old_soia

    def test_geoip_does_not_scan_third_party_proxy_config_dirs(self) -> None:
        from backend.geoip import _default_candidates

        candidates = _default_candidates()
        for forbidden in ("clash", "mihomo", "sing-box"):
            for path in candidates:
                self.assertNotIn(forbidden, path.lower())

    def test_server_daemon_threads_and_parent_watchdog(self) -> None:
        from backend.main import _LocalNetworkServer, _start_parent_watcher

        self.assertTrue(_LocalNetworkServer.daemon_threads)
        stop_event = threading.Event()
        triggered = threading.Event()
        watcher = _start_parent_watcher(stop_event, triggered.set, expected_parent_pid=99999999)
        try:
            self.assertTrue(triggered.wait(timeout=2.0))
        finally:
            stop_event.set()
            watcher.join(timeout=2.0)


if __name__ == "__main__":
    unittest.main()
