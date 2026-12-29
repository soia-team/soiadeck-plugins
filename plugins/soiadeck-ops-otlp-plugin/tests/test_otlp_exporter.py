#!/usr/bin/env python3
"""Isolated unit self-tests for plugins/soiadeck-ops-otlp-plugin (pure stdlib)."""

from __future__ import annotations

import http.server
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_ROOT))

from backend.config import load_exporter_config  # noqa: E402
from backend.exporter_worker import ExporterWorker  # noqa: E402
from backend.otlp_formatter import build_otlp_payload, row_to_otlp_span  # noqa: E402


class OtlpExporterTests(unittest.TestCase):
    def test_default_disabled_and_secret_masked_summary(self) -> None:
        with tempfile.TemporaryDirectory(prefix="otlp-cfg-") as tmp:
            cfg_dir = Path(tmp) / "config"
            cfg_dir.mkdir(parents=True)
            secrets_file = cfg_dir / "secrets.json"
            cfg = load_exporter_config(cfg_dir, secrets_file)
            self.assertFalse(cfg.enabled)
            self.assertEqual(cfg.collector_endpoint, "")
            self.assertFalse(cfg.auth_header_configured)

            (cfg_dir / "settings.json").write_text(
                json.dumps(
                    {
                        "enabled": True,
                        "collector_endpoint": "http://127.0.0.1:4318/v1/traces",
                        "auth_header_name": "X-OTLP-Key",
                    }
                ),
                encoding="utf-8",
            )
            secret_token = "otlp-super-secret-value-917"
            secrets_file.write_text(json.dumps({"auth_header_value": secret_token}), encoding="utf-8")
            os.chmod(secrets_file, 0o600)

            loaded = load_exporter_config(cfg_dir, secrets_file)
            self.assertTrue(loaded.enabled)
            self.assertEqual(loaded.auth_header_value, secret_token)
            summary_json = json.dumps(loaded.safe_summary())
            self.assertNotIn(secret_token, summary_json)
            self.assertTrue(loaded.safe_summary()["auth_header_configured"])

    def test_otlp_formatter_metadata_only_and_strips_queries_and_paths(self) -> None:
        row = {
            "request_id": "req-917-1",
            "recorded_at": 1700000000123,
            "method": "POST",
            "route_id": "platform.settings.execute",
            "owner": "platform",
            "surface": "main-console",
            "path_template": "/api/settings?secret_token=abc",
            "status": 502,
            "elapsed_ms": 42,
            "client_type": "web",
            "error_code": "dependency.provider_unhealthy",
            "source": "gateway",
            "request_bytes": 128,
            "response_bytes": 64,
        }
        span = row_to_otlp_span(row)
        self.assertEqual(len(span["traceId"]), 32)
        self.assertEqual(len(span["spanId"]), 16)
        self.assertEqual(span["name"], "POST /api/settings")
        self.assertEqual(span["status"], {"code": 2})
        serialized = json.dumps(build_otlp_payload([row]))
        self.assertNotIn("secret_token", serialized)
        self.assertNotIn("abc", serialized)

    def test_worker_exports_with_secret_header_and_counts_failures(self) -> None:
        received_headers: list[dict[str, str]] = []
        received_bodies: list[dict[str, object]] = []

        class _CollectorHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length)
                received_headers.append({k.lower(): v for k, v in self.headers.items()})
                received_bodies.append(json.loads(raw.decode("utf-8")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        class _PlatformHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.headers.get("X-SoiaDeck-Plugin-Obs-Token") != "obs-read-tok":
                    self.send_response(401)
                    self.end_headers()
                    return
                body = json.dumps(
                    {
                        "items": [
                            {
                                "request_id": "req-1",
                                "recorded_at": 1700000005000,
                                "method": "GET",
                                "route_id": "platform.ping.read",
                                "owner": "platform",
                                "surface": "main-console",
                                "path_template": "/api/ping",
                                "status": 200,
                                "elapsed_ms": 5,
                                "client_type": "web",
                                "source": "gateway",
                            }
                        ]
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        collector = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CollectorHandler)
        platform = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _PlatformHandler)
        threading.Thread(target=collector.serve_forever, daemon=True).start()
        threading.Thread(target=platform.serve_forever, daemon=True).start()

        old_base = os.environ.get("PLUGIN_PLATFORM_BASE_URL")
        old_tok = os.environ.get("PLUGIN_PLATFORM_OBS_TOKEN")
        try:
            os.environ["PLUGIN_PLATFORM_BASE_URL"] = f"http://127.0.0.1:{platform.server_address[1]}"
            os.environ["PLUGIN_PLATFORM_OBS_TOKEN"] = "obs-read-tok"

            with tempfile.TemporaryDirectory(prefix="otlp-worker-") as tmp:
                root = Path(tmp)
                cfg_dir = root / "config"
                data_dir = root / "data"
                cfg_dir.mkdir(parents=True)
                data_dir.mkdir(parents=True)
                secrets_file = cfg_dir / "secrets.json"

                worker = ExporterWorker(
                    data_dir=data_dir,
                    config_loader=lambda: load_exporter_config(cfg_dir, secrets_file),
                )
                worker._last_recorded_at = 0

                disabled_res = worker.export_once()
                self.assertTrue(disabled_res["ok"])
                self.assertEqual(disabled_res["exported"], 0)
                self.assertEqual(len(received_bodies), 0)

                (cfg_dir / "settings.json").write_text(
                    json.dumps(
                        {
                            "enabled": True,
                            "collector_endpoint": f"http://127.0.0.1:{collector.server_address[1]}/v1/traces",
                            "auth_header_name": "X-OTLP-Auth",
                        }
                    ),
                    encoding="utf-8",
                )
                secrets_file.write_text(json.dumps({"auth_header_value": "Bearer secret-917"}), encoding="utf-8")
                worker.reload_config()

                res_ok = worker.export_once()
                self.assertTrue(res_ok["ok"])
                self.assertEqual(res_ok["exported"], 1)
                self.assertEqual(received_headers[0].get("x-otlp-auth"), "Bearer secret-917")
                self.assertEqual(worker.internal_health()["self_reported_counters"][0]["count"], 1)

                collector.shutdown()
                collector.server_close()

                # Seed a new unexported row by rewinding cursor slightly and clearing seen_ids
                worker._last_recorded_at = 0
                worker._seen_ids = []
                res_fail = worker.export_once()
                self.assertFalse(res_fail["ok"])
                counters = {item["key"]: item for item in worker.internal_health()["self_reported_counters"]}
                self.assertEqual(counters["export_failures"]["count"], 1)
        finally:
            if old_base is None:
                os.environ.pop("PLUGIN_PLATFORM_BASE_URL", None)
            else:
                os.environ["PLUGIN_PLATFORM_BASE_URL"] = old_base
            if old_tok is None:
                os.environ.pop("PLUGIN_PLATFORM_OBS_TOKEN", None)
            else:
                os.environ["PLUGIN_PLATFORM_OBS_TOKEN"] = old_tok
            platform.shutdown()
            platform.server_close()

    def test_worker_startup_grace_defers_platform_unreachable_until_expired_or_ready(self) -> None:
        old_base = os.environ.get("PLUGIN_PLATFORM_BASE_URL")
        old_tok = os.environ.get("PLUGIN_PLATFORM_OBS_TOKEN")
        now_box = [100.0]

        with tempfile.TemporaryDirectory(prefix="otlp-grace-") as tmp:
            root = Path(tmp)
            cfg_dir = root / "config"
            data_dir = root / "data"
            cfg_dir.mkdir(parents=True)
            data_dir.mkdir(parents=True)
            secrets_file = cfg_dir / "secrets.json"
            (cfg_dir / "settings.json").write_text(
                json.dumps({"enabled": True, "collector_endpoint": "http://127.0.0.1:4318/v1/traces"}),
                encoding="utf-8",
            )
            os.environ["PLUGIN_PLATFORM_BASE_URL"] = "http://127.0.0.1:9"
            os.environ["PLUGIN_PLATFORM_OBS_TOKEN"] = "obs-grace-tok"
            try:
                worker = ExporterWorker(
                    data_dir=data_dir,
                    config_loader=lambda: load_exporter_config(cfg_dir, secrets_file),
                    startup_grace_seconds=5.0,
                    monotonic_clock=lambda: now_box[0],
                )
                worker._started_at = 100.0

                deferred = worker.export_once(allow_startup_grace=True)
                self.assertTrue(deferred["ok"])
                self.assertTrue(deferred["startup_deferred"])
                self.assertEqual(deferred["export_failures"], 0)
                self.assertIsNone(deferred["last_error_code"])

                # Manual export_once (e.g. explicit /flush) must still report errors immediately.
                manual_fail = worker.export_once()
                self.assertFalse(manual_fail["ok"])
                self.assertEqual(manual_fail["export_failures"], 1)
                self.assertEqual(manual_fail["last_error_code"], "platform_unreachable")

                # Once grace expires, background polling counts platform_unreachable too.
                now_box[0] = 106.0
                expired_fail = worker.export_once(allow_startup_grace=True)
                self.assertFalse(expired_fail["ok"])
                self.assertEqual(expired_fail["export_failures"], 2)
                self.assertEqual(expired_fail["last_error_code"], "platform_unreachable")

                # If platform has already become ready, even within grace a drop is counted.
                now_box[0] = 101.0
                worker._platform_ready = True
                drop_after_ready = worker.export_once(allow_startup_grace=True)
                self.assertFalse(drop_after_ready["ok"])
                self.assertEqual(drop_after_ready["export_failures"], 3)
            finally:
                if old_base is None:
                    os.environ.pop("PLUGIN_PLATFORM_BASE_URL", None)
                else:
                    os.environ["PLUGIN_PLATFORM_BASE_URL"] = old_base
                if old_tok is None:
                    os.environ.pop("PLUGIN_PLATFORM_OBS_TOKEN", None)
                else:
                    os.environ["PLUGIN_PLATFORM_OBS_TOKEN"] = old_tok

    def test_server_daemon_threads_and_parent_watchdog(self) -> None:
        from backend.main import _OtlpPluginServer, _start_parent_watcher

        self.assertTrue(_OtlpPluginServer.daemon_threads)
        stop_event = threading.Event()
        triggered = threading.Event()
        watcher = _start_parent_watcher(stop_event, triggered.set, expected_parent_pid=99999999)
        try:
            self.assertTrue(triggered.wait(timeout=2.0))
        finally:
            stop_event.set()
            watcher.join(timeout=2.0)

    def test_install_start_health_flush_stop_uninstall_zero_residue(self) -> None:
        import hashlib
        import shutil
        import subprocess
        import time
        import urllib.error
        import urllib.request
        import zipfile

        tools_dir = str(PLUGIN_ROOT.parents[1] / "tools")
        inserted = tools_dir not in sys.path
        if inserted:
            sys.path.insert(0, tools_dir)
        try:
            import build_package
        finally:
            if inserted and tools_dir in sys.path:
                sys.path.remove(tools_dir)

        received_headers: list[dict[str, str]] = []
        received_bodies: list[dict[str, object]] = []
        event_ts = int(time.time() * 1000) + 1000

        class _CollectorHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or "0")
                raw = self.rfile.read(length)
                received_headers.append({k.lower(): v for k, v in self.headers.items()})
                received_bodies.append(json.loads(raw.decode("utf-8")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        class _PlatformHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.headers.get("X-SoiaDeck-Plugin-Obs-Token") != "obs-smoke-tok":
                    self.send_response(401)
                    self.end_headers()
                    return
                body = json.dumps(
                    {
                        "items": [
                            {
                                "request_id": "req-smoke-1",
                                "recorded_at": event_ts,
                                "method": "GET",
                                "route_id": "platform.health.read",
                                "owner": "platform",
                                "surface": "main-console",
                                "path_template": "/api/health?token=should-not-leak",
                                "status": 200,
                                "elapsed_ms": 4,
                                "client_type": "web",
                                "source": "gateway",
                            }
                        ]
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        collector = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _CollectorHandler)
        platform = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _PlatformHandler)
        threading.Thread(target=collector.serve_forever, daemon=True).start()
        threading.Thread(target=platform.serve_forever, daemon=True).start()

        try:
            with tempfile.TemporaryDirectory(prefix="otlp-smoke-") as tmp:
                sandbox = Path(tmp)
                build_dir = sandbox / "build"
                install_dir = sandbox / "installed"
                cfg_dir = sandbox / "config"
                data_dir = sandbox / "data"
                rt_dir = sandbox / "runtime"
                for d in (install_dir, cfg_dir, data_dir, rt_dir):
                    d.mkdir(parents=True)

                built = build_package.build_plugin_package(PLUGIN_ROOT, build_dir)
                zip_path = Path(str(built["zip_path"]))
                with zipfile.ZipFile(zip_path, "r") as zf:
                    zf.extractall(install_dir)

                checksums = (install_dir / "checksums.txt").read_text(encoding="utf-8").splitlines()
                self.assertTrue(checksums)
                for line in checksums:
                    expected_hex, rel_path = line.split("  ", 1)
                    actual_hex = hashlib.sha256((install_dir / rel_path).read_bytes()).hexdigest()
                    self.assertEqual(actual_hex, expected_hex, rel_path)

                manifest = json.loads((install_dir / "soiadeck-plugin.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["plugin_id"], "soiadeck-ops-otlp-plugin")
                self.assertEqual(manifest["runtime"], "subprocess")

                settings_file = cfg_dir / "settings.json"
                secrets_file = cfg_dir / "secrets.json"
                port_file = rt_dir / "port.json"
                secret_header_val = "Bearer otlp-smoke-secret-value"
                settings_file.write_text(json.dumps({"enabled": False}), encoding="utf-8")
                secrets_file.write_text(json.dumps({"auth_header_value": secret_header_val}), encoding="utf-8")
                os.chmod(secrets_file, 0o600)

                proxy_token = "otlp-smoke-proxy-token"
                env = dict(os.environ)
                env.update(
                    {
                        "PLUGIN_ID": manifest["plugin_id"],
                        "PLUGIN_VERSION": manifest["version"],
                        "PLUGIN_CONFIG_DIR": str(cfg_dir),
                        "PLUGIN_SECRETS_FILE": str(secrets_file),
                        "PLUGIN_DATA_DIR": str(data_dir),
                        "PLUGIN_BIND_HOST": "127.0.0.1",
                        "PLUGIN_BIND_PORT": "0",
                        "PLUGIN_PORT_FILE": str(port_file),
                        "PLUGIN_PROXY_TOKEN": proxy_token,
                        "PLUGIN_PLATFORM_BASE_URL": f"http://127.0.0.1:{platform.server_address[1]}",
                        "PLUGIN_PLATFORM_OBS_TOKEN": "obs-smoke-tok",
                    }
                )
                proc = subprocess.Popen(
                    [sys.executable, str(install_dir / "backend" / "main.py")],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                try:
                    deadline = time.monotonic() + 5.0
                    bound_port = 0
                    while time.monotonic() < deadline:
                        if port_file.is_file():
                            doc = json.loads(port_file.read_text(encoding="utf-8"))
                            bound_port = int(doc.get("port") or 0)
                            if bound_port > 0:
                                break
                        time.sleep(0.05)
                    self.assertGreater(bound_port, 0)

                    for probe_path in (
                        "/health",
                        "/_internal/health",
                        "/api/plugins/soiadeck-ops-otlp-plugin/health",
                        "/api/plugins/soiadeck-ops-otlp-plugin/status",
                    ):
                        with self.assertRaises(urllib.error.HTTPError) as unauth:
                            urllib.request.urlopen(f"http://127.0.0.1:{bound_port}{probe_path}", timeout=2.0)
                        self.assertEqual(unauth.exception.code, 403)
                        unauth.exception.close()

                        req = urllib.request.Request(
                            f"http://127.0.0.1:{bound_port}{probe_path}",
                            headers={"X-SoiaDeck-Proxy-Token": proxy_token},
                        )
                        with urllib.request.urlopen(req, timeout=2.0) as resp:
                            self.assertEqual(resp.status, 200)
                            payload = json.loads(resp.read().decode("utf-8"))
                        self.assertTrue(payload["ok"])
                        self.assertNotIn(secret_header_val, json.dumps(payload))

                    disabled_flush_req = urllib.request.Request(
                        f"http://127.0.0.1:{bound_port}/api/plugins/soiadeck-ops-otlp-plugin/flush",
                        data=b"{}",
                        method="POST",
                        headers={
                            "Content-Type": "application/json",
                            "X-SoiaDeck-Proxy-Token": proxy_token,
                        },
                    )
                    with urllib.request.urlopen(disabled_flush_req, timeout=3.0) as disabled_resp:
                        disabled_doc = json.loads(disabled_resp.read().decode("utf-8"))
                    self.assertTrue(disabled_doc["ok"])
                    self.assertFalse(disabled_doc["enabled"])
                    self.assertEqual(disabled_doc["exported"], 0)

                    settings_file.write_text(
                        json.dumps(
                            {
                                "enabled": True,
                                "collector_endpoint": f"http://127.0.0.1:{collector.server_address[1]}/v1/traces",
                                "auth_header_name": "X-OTLP-Auth",
                                "poll_interval_seconds": 60,
                            }
                        ),
                        encoding="utf-8",
                    )
                    reload_req = urllib.request.Request(
                        f"http://127.0.0.1:{bound_port}/_internal/config",
                        data=b"{}",
                        method="POST",
                        headers={
                            "Content-Type": "application/json",
                            "X-SoiaDeck-Proxy-Token": proxy_token,
                        },
                    )
                    with urllib.request.urlopen(reload_req, timeout=2.0) as reload_resp:
                        reload_doc = json.loads(reload_resp.read().decode("utf-8"))
                    self.assertTrue(reload_doc["ok"])
                    self.assertTrue(reload_doc["enabled"])

                    # Wait cleanly if the config-reload wake triggered an in-flight single-flight export.
                    export_deadline = time.monotonic() + 3.0
                    flush_doc: dict[str, object] = {}
                    while time.monotonic() < export_deadline:
                        flush_req = urllib.request.Request(
                            f"http://127.0.0.1:{bound_port}/api/plugins/soiadeck-ops-otlp-plugin/flush",
                            data=b"{}",
                            method="POST",
                            headers={
                                "Content-Type": "application/json",
                                "X-SoiaDeck-Proxy-Token": proxy_token,
                            },
                        )
                        with urllib.request.urlopen(flush_req, timeout=3.0) as flush_resp:
                            flush_doc = json.loads(flush_resp.read().decode("utf-8"))
                        if int(flush_doc.get("exported_spans") or 0) >= 1:
                            break
                        time.sleep(0.05)
                    self.assertEqual(int(flush_doc.get("exported_spans") or 0), 1)
                    self.assertEqual(len(received_bodies), 1)
                    self.assertEqual(received_headers[0].get("x-otlp-auth"), secret_header_val)
                    self.assertNotIn("should-not-leak", json.dumps(received_bodies[0]))

                    health_req = urllib.request.Request(
                        f"http://127.0.0.1:{bound_port}/api/plugins/soiadeck-ops-otlp-plugin/health",
                        headers={"X-SoiaDeck-Proxy-Token": proxy_token},
                    )
                    with urllib.request.urlopen(health_req, timeout=2.0) as health_resp:
                        health_doc = json.loads(health_resp.read().decode("utf-8"))
                    counters = {c["key"]: c["count"] for c in health_doc["self_reported_counters"]}
                    self.assertEqual(counters["exported_spans"], 1)
                    self.assertEqual(counters["export_failures"], 0)
                    self.assertNotIn(secret_header_val, json.dumps(health_doc))
                finally:
                    proc.terminate()
                    _stdout_b, stderr_b = proc.communicate(timeout=3.0)
                    err_text = (stderr_b or b"").decode("utf-8", errors="replace")
                    self.assertNotIn(secret_header_val, err_text)
                    self.assertNotIn("obs-smoke-tok", err_text)
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(sorted(p.name for p in data_dir.iterdir()), ["cursor.json"])

                for target in (build_dir, install_dir, cfg_dir, data_dir, rt_dir):
                    shutil.rmtree(target)
                self.assertEqual(list(sandbox.iterdir()), [])
        finally:
            collector.shutdown()
            collector.server_close()
            platform.shutdown()
            platform.server_close()


if __name__ == "__main__":
    unittest.main()
