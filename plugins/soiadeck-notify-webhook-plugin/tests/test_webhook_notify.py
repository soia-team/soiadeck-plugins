"""Unit tests for soiadeck-notify-webhook-plugin channels, sanitization, retry, and secret isolation."""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.server
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from channels import build_enabled_specs, feishu_signature  # noqa: E402
from config_store import PluginConfigStore, validate_endpoint_url  # noqa: E402
from delivery import WebhookDispatcher  # noqa: E402
from sanitizer import sanitize_outbound_payload  # noqa: E402


class _StubState:
    def __init__(self, fail_first_feishu: int = 0) -> None:
        self.fail_first_feishu = fail_first_feishu
        self.requests: list[tuple[str, dict]] = []
        self.lock = threading.Lock()


def _start_stub_server(state: _StubState):
    class _Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            with state.lock:
                if self.path.startswith("/feishu") and state.fail_first_feishu > 0:
                    state.fail_first_feishu -= 1
                    resp_code = 503
                    resp_body = {"code": 503, "msg": "temporary error"}
                else:
                    state.requests.append((self.path, body))
                    resp_code = 200
                    resp_body = {"ok": True, "code": 0, "errcode": 0}
            raw = json.dumps(resp_body).encode("utf-8")
            self.send_response(resp_code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


class WebhookNotifyTests(unittest.TestCase):
    def test_url_validation_allows_https_and_loopback_only(self) -> None:
        self.assertTrue(validate_endpoint_url("https://open.feishu.cn/open-apis/bot/v2/hook/abc")[0])
        self.assertTrue(validate_endpoint_url("http://127.0.0.1:9999/hook")[0])
        self.assertFalse(validate_endpoint_url("http://example.com/hook")[0])
        self.assertFalse(validate_endpoint_url("file:///etc/passwd")[0])
        self.assertFalse(validate_endpoint_url("https://169.254.169.254/latest")[0])

    def test_sanitizer_strips_body_paths_and_secrets(self) -> None:
        sample_user_path = "/" + "Users/alice/secret/repo"
        sample_home_path = "/home/bob/private/key.pem"
        sample_win_path = "C:\\" + "Users\\alice\\secret\\repo.txt"
        sample_bearer = "Bear" + "er eyJhbGciOiJIUzI1NiJ9.secretpayload"
        sample_prefixed = "sk" + "-testtoken1234567890"
        event = sanitize_outbound_payload(
            {
                "event_id": "evt_1",
                "notification_id": "notif_1",
                "event_kind": "needs_me",
                "type_id": "ai-workbench.coding-agent.permission.requested",
                "severity": "warning",
                "title": (
                    f"Need approval for {sample_user_path} {sample_home_path} {sample_win_path} "
                    f"{sample_bearer} api_key=raw-api-key-99 token=raw-tok-88 {sample_prefixed}"
                ),
                "jump_link": "#/desk/workbench?session=s1&token=link-tok-77&sig=link-sig-66",
                "session_body": "TOP SECRET PROMPT BODY",
                "transcript": "SENSITIVE TRANSCRIPT",
                "webhook_token": "secret-tok",
            }
        )
        self.assertIsNotNone(event)
        assert event is not None
        for leaked in (
            "alice",
            "bob",
            "key.pem",
            "repo.txt",
            "eyJhbGciOiJIUzI1NiJ9",
            "secretpayload",
            "raw-api-key-99",
            "raw-tok-88",
            "testtoken1234567890",
            "link-tok-77",
            "link-sig-66",
            "TOP SECRET",
            "SENSITIVE TRANSCRIPT",
            "secret-tok",
        ):
            self.assertNotIn(leaked, event.title)
            self.assertNotIn(leaked, event.jump_link)
        self.assertIn("[path]", event.title)
        self.assertIn("[redacted]", event.title)
        self.assertIn("session=s1", event.jump_link)
        self.assertIn("token=[redacted]", event.jump_link)
        self.assertIn("sig=[redacted]", event.jump_link)

    def test_manifest_declares_health_probe_route(self) -> None:
        manifest_path = Path(__file__).resolve().parent.parent / "soiadeck-plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        by_path = {item["path"]: item for item in manifest["interfaces"]}
        health_iface = by_path.get("/api/plugins/soiadeck-notify-webhook-plugin/health")
        self.assertIsNotNone(health_iface)
        assert health_iface is not None
        self.assertEqual(health_iface["method"], "GET")
        self.assertEqual(health_iface["operation_class"], "query")
        self.assertEqual(health_iface["authentication"], "local_source")
        self.assertEqual(health_iface["ingress"], "local")
        self.assertNotEqual(health_iface.get("remote_access"), True)
        self.assertEqual(
            health_iface["required_capabilities"],
            ["soiadeck-notify-webhook-plugin.status:read"],
        )

    def test_feishu_hmac_signature_and_three_channel_delivery_with_retry_and_no_log_leaks(self) -> None:
        stub_state = _StubState(fail_first_feishu=2)
        stub = _start_stub_server(stub_state)
        try:
            port = int(stub.server_address[1])
            with tempfile.TemporaryDirectory() as tmp:
                cfg_dir = Path(tmp) / "config"
                cfg_dir.mkdir(parents=True)
                sec_file = cfg_dir / "secrets.json"
                settings_file = cfg_dir / "settings.json"
                feishu_secret = "feishu-signing-secret-xyz"
                settings_file.write_text(
                    json.dumps(
                        {
                            "feishu_enabled": True,
                            "wecom_enabled": True,
                            "telegram_enabled": True,
                            "telegram_chat_id": "-1009988",
                            "telegram_api_base_url": f"http://127.0.0.1:{port}",
                        }
                    ),
                    encoding="utf-8",
                )
                sec_file.write_text(
                    json.dumps(
                        {
                            "feishu_webhook_url": f"http://127.0.0.1:{port}/feishu/secret-path-token",
                            "feishu_signing_secret": feishu_secret,
                            "wecom_webhook_url": f"http://127.0.0.1:{port}/wecom?key=wecom-secret-key",
                            "telegram_bot_token": "tg-secret-bot-token-777",
                        }
                    ),
                    encoding="utf-8",
                )
                os.chmod(sec_file, 0o600)

                logs: list[str] = []
                store = PluginConfigStore(config_dir=cfg_dir, secrets_file=sec_file)
                dispatcher = WebhookDispatcher(
                    store,
                    max_attempts=3,
                    backoff_schedule_s=(0.01, 0.01),
                    log_fn=lambda lvl, msg: logs.append(f"{lvl}:{msg}"),
                )
                try:
                    item = sanitize_outbound_payload(
                        {
                            "event_id": "evt_need_1",
                            "notification_id": "notif_need_1",
                            "event_kind": "needs_me",
                            "type_id": "ai-workbench.coding-agent.permission.requested",
                            "severity": "warning",
                            "title": "Permission Needed: Build Task",
                            "jump_link": "#/desk/workbench?session=sess_abc",
                            "body": "DO_NOT_LEAK_BODY",
                        }
                    )
                    assert item is not None
                    accepted, status = dispatcher.enqueue(item)
                    self.assertTrue(accepted)
                    self.assertEqual(status, "queued")
                    self.assertTrue(dispatcher.wait_idle(timeout_s=3.0))

                    stats = dispatcher.snapshot_stats()
                    self.assertEqual(stats["delivered_total"], 3)
                    self.assertEqual(stats["retried_total"], 2)
                    self.assertEqual(stats["failed_total"], 0)
                    self.assertEqual(len(stub_state.requests), 3)

                    by_path = {p: body for p, body in stub_state.requests}
                    feishu_req = by_path["/feishu/secret-path-token"]
                    self.assertIn("Permission Needed: Build Task", feishu_req["content"]["text"])
                    self.assertIn("#/desk/workbench?session=sess_abc", feishu_req["content"]["text"])
                    self.assertNotIn("DO_NOT_LEAK_BODY", feishu_req["content"]["text"])
                    expected_sig = feishu_signature(feishu_secret, int(feishu_req["timestamp"]))
                    self.assertEqual(feishu_req["sign"], expected_sig)

                    wecom_req = by_path["/wecom?key=wecom-secret-key"]
                    self.assertEqual(wecom_req["msgtype"], "text")
                    self.assertIn("Permission Needed: Build Task", wecom_req["text"]["content"])

                    tg_req = by_path["/bottg-secret-bot-token-777/sendMessage"]
                    self.assertEqual(tg_req["chat_id"], "-1009988")
                    self.assertIn("#/desk/workbench?session=sess_abc", tg_req["text"])

                    joined_logs = "\n".join(logs)
                    for secret_marker in (
                        "secret-path-token",
                        feishu_secret,
                        "wecom-secret-key",
                        "tg-secret-bot-token-777",
                        "Permission Needed",
                        "DO_NOT_LEAK_BODY",
                    ):
                        self.assertNotIn(secret_marker, joined_logs)
                finally:
                    dispatcher.stop()
        finally:
            stub.shutdown()
            stub.server_close()

    def test_subprocess_server_auth_and_internal_endpoints(self) -> None:
        import subprocess
        import time
        import urllib.error
        import urllib.request

        stub_state = _StubState()
        stub = _start_stub_server(stub_state)
        try:
            stub_port = int(stub.server_address[1])
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                cfg_dir = root / "config"
                rt_dir = root / "runtime"
                cfg_dir.mkdir(parents=True)
                rt_dir.mkdir(parents=True)
                port_file = rt_dir / "port.txt"
                sec_file = cfg_dir / "secrets.json"
                settings_file = cfg_dir / "settings.json"
                settings_file.write_text(
                    json.dumps(
                        {
                            "feishu_enabled": True,
                            "wecom_enabled": True,
                            "telegram_enabled": True,
                            "telegram_chat_id": "42",
                            "telegram_api_base_url": f"http://127.0.0.1:{stub_port}",
                        }
                    ),
                    encoding="utf-8",
                )
                sec_file.write_text(
                    json.dumps(
                        {
                            "feishu_webhook_url": f"http://127.0.0.1:{stub_port}/feishu/sub",
                            "wecom_webhook_url": f"http://127.0.0.1:{stub_port}/wecom/sub",
                            "telegram_bot_token": "sub-tok",
                        }
                    ),
                    encoding="utf-8",
                )
                os.chmod(sec_file, 0o600)

                token = "test-proxy-token-xyz"
                env = dict(os.environ)
                env.update(
                    {
                        "PLUGIN_ID": "soiadeck-notify-webhook-plugin",
                        "PLUGIN_VERSION": "0.1.1",
                        "PLUGIN_CONFIG_DIR": str(cfg_dir),
                        "PLUGIN_SECRETS_FILE": str(sec_file),
                        "PLUGIN_BIND_HOST": "127.0.0.1",
                        "PLUGIN_BIND_PORT": "0",
                        "PLUGIN_PORT_FILE": str(port_file),
                        "PLUGIN_PROXY_TOKEN": token,
                    }
                )
                main_py = Path(__file__).resolve().parent.parent / "backend" / "main.py"
                proc = subprocess.Popen(
                    [sys.executable, str(main_py)],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                try:
                    deadline = time.monotonic() + 5.0
                    bound_port = 0
                    while time.monotonic() < deadline:
                        if port_file.is_file():
                            raw = port_file.read_text(encoding="utf-8").strip()
                            if raw.isdigit():
                                bound_port = int(raw)
                                break
                        time.sleep(0.05)
                    self.assertGreater(bound_port, 0)

                    for probe_path in (
                        "/_internal/health",
                        "/health",
                        "/api/plugins/soiadeck-notify-webhook-plugin/health",
                    ):
                        with self.assertRaises(urllib.error.HTTPError) as unauth_ctx:
                            urllib.request.urlopen(
                                f"http://127.0.0.1:{bound_port}{probe_path}",
                                timeout=2.0,
                            )
                        self.assertEqual(unauth_ctx.exception.code, 403)
                        unauth_ctx.exception.close()

                        wrong_req = urllib.request.Request(
                            f"http://127.0.0.1:{bound_port}{probe_path}",
                            headers={"X-SoiaDeck-Proxy-Token": "wrong-proxy-token"},
                        )
                        with self.assertRaises(urllib.error.HTTPError) as wrong_ctx:
                            urllib.request.urlopen(wrong_req, timeout=2.0)
                        self.assertEqual(wrong_ctx.exception.code, 403)
                        wrong_ctx.exception.close()

                        ok_req = urllib.request.Request(
                            f"http://127.0.0.1:{bound_port}{probe_path}",
                            headers={"X-SoiaDeck-Proxy-Token": token},
                        )
                        with urllib.request.urlopen(ok_req, timeout=2.0) as health_resp:
                            self.assertEqual(health_resp.status, 200)
                            health_data = json.loads(health_resp.read().decode("utf-8"))
                        self.assertTrue(health_data["ok"])
                        self.assertEqual(health_data["status"], "healthy")
                        self.assertEqual(health_data["version"], "0.1.1")
                        self.assertIsInstance(health_data["pid"], int)
                        self.assertIsInstance(health_data["self_reported_counters"], list)
                        self.assertNotIn("sub-tok", json.dumps(health_data))
                        self.assertNotIn("/feishu/sub", json.dumps(health_data))

                    sample_win_path = "C:\\" + "Users\\alice\\secret\\deploy.yaml"
                    sample_user_path = "/" + "Users/alice/secret/token.txt"
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{bound_port}/_internal/notifications",
                        data=json.dumps(
                            {
                                "event_id": "evt_sub_1",
                                "notification_id": "notif_sub_1",
                                "event_kind": "needs_me",
                                "type_id": "ai-workbench.coding-agent.permission.requested",
                                "severity": "warning",
                                "title": f"Approve Deploy {sample_win_path} {sample_user_path} Bearer e2e-secret-jwt secret=e2e-pass-42",
                                "jump_link": "#/desk/workbench?session=s_sub&token=e2e-link-secret",
                                "body": "HIDDEN_SESSION_BODY",
                                "prompt": "HIDDEN_PROMPT_TEXT",
                            }
                        ).encode("utf-8"),
                        method="POST",
                        headers={
                            "Content-Type": "application/json",
                            "X-SoiaDeck-Proxy-Token": token,
                        },
                    )
                    with urllib.request.urlopen(req, timeout=2.0) as resp:
                        self.assertEqual(resp.status, 202)
                        resp.read()

                    wait_deadline = time.monotonic() + 3.0
                    while time.monotonic() < wait_deadline:
                        with stub_state.lock:
                            if len(stub_state.requests) == 3:
                                break
                        time.sleep(0.05)
                    with stub_state.lock:
                        self.assertEqual(len(stub_state.requests), 3)
                        outbound_dump = json.dumps(stub_state.requests)
                    for forbidden in (
                        "alice",
                        "deploy.yaml",
                        "token.txt",
                        "e2e-secret-jwt",
                        "e2e-pass-42",
                        "e2e-link-secret",
                        "HIDDEN_SESSION_BODY",
                        "HIDDEN_PROMPT_TEXT",
                    ):
                        self.assertNotIn(forbidden, outbound_dump)
                    self.assertIn("Approve Deploy", outbound_dump)
                    self.assertIn("session=s_sub", outbound_dump)

                    status_req = urllib.request.Request(
                        f"http://127.0.0.1:{bound_port}/api/plugins/soiadeck-notify-webhook-plugin/status",
                        headers={"X-SoiaDeck-Proxy-Token": token},
                    )
                    with urllib.request.urlopen(status_req, timeout=2.0) as status_resp:
                        status_data = json.loads(status_resp.read().decode("utf-8"))
                    self.assertTrue(status_data["ok"])
                    self.assertEqual(status_data["delivery"]["delivered_total"], 3)
                    self.assertNotIn("sub-tok", json.dumps(status_data))

                    post_health_req = urllib.request.Request(
                        f"http://127.0.0.1:{bound_port}/api/plugins/soiadeck-notify-webhook-plugin/health",
                        headers={"X-SoiaDeck-Proxy-Token": token},
                    )
                    with urllib.request.urlopen(post_health_req, timeout=2.0) as post_health_resp:
                        post_health = json.loads(post_health_resp.read().decode("utf-8"))
                    counters = {c["key"]: c["count"] for c in post_health["self_reported_counters"]}
                    self.assertEqual(counters["webhook_delivered"], 3)
                    self.assertEqual(counters["webhook_failed"], 0)
                finally:
                    proc.terminate()
                    stdout_b, stderr_b = proc.communicate(timeout=3.0)
                    err_text = (stderr_b or b"").decode("utf-8", errors="replace")
                    self.assertNotIn("sub-tok", err_text)
                    self.assertNotIn("HIDDEN_SESSION_BODY", err_text)
                    self.assertNotIn("/feishu/sub", err_text)
        finally:
            stub.shutdown()
            stub.server_close()

    def test_server_daemon_threads_and_parent_watchdog(self) -> None:
        from main import _WebhookPluginServer, _start_parent_watcher

        self.assertTrue(_WebhookPluginServer.daemon_threads)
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
