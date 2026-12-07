"""Pure-stdlib regression tests for live SoiaDeck <-> browser-host integration contracts."""

from __future__ import annotations

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import selectors
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_ROOT))

from backend.browser_engine import BrowserEngine  # noqa: E402
from backend.browser_host_p1_4.cdp_channel import CdpCommandError, CdpTimeoutError  # noqa: E402
from backend.browser_host_p1_4.input_control import BrowserSessionState, InputControlService, SessionRegistry  # noqa: E402
from backend.browser_host_p1_4.p1_4_http import BrowserHostP14Runtime, NullCdpTransport, start_p1_4_http_server  # noqa: E402
from backend.engine_adapters import BrowserEngineCdpTransport  # noqa: E402
from backend.takeover_notifications import DaemonHttpNotificationSink, TakeoverNotificationBridge  # noqa: E402


class _FakeCdpTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, object] | None, str | None]] = []
        self.fail_next: Exception | None = None
        self.nav_history = {
            "currentIndex": 1,
            "entries": [
                {"id": 1, "url": "https://example.org/a", "title": "Page A"},
                {"id": 2, "url": "https://example.org/b", "title": "Page B"},
            ],
        }

    def call(self, method: str, params=None, *, cdp_session_id=None, timeout_s=10.0):
        del timeout_s
        self.calls.append((method, params, cdp_session_id))
        if self.fail_next is not None:
            exc = self.fail_next
            self.fail_next = None
            raise exc
        if method == "Page.getNavigationHistory":
            return dict(self.nav_history)
        if method == "Runtime.evaluate":
            return {"result": {"value": {"has_selection": False, "can_paste": True, "link_url": "https://example.org/link"}}}
        return {}

    def subscribe_event(self, method: str, callback):
        del method, callback
        return lambda: None

    def close(self) -> None:
        return None


def _read_ready(proc: subprocess.Popen[str], timeout_s: float = 8.0) -> dict[str, object]:
    assert proc.stdout is not None
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    deadline = time.monotonic() + timeout_s
    try:
        while time.monotonic() < deadline:
            events = sel.select(timeout=max(0.05, deadline - time.monotonic()))
            if not events:
                continue
            line = proc.stdout.readline()
            if line:
                return json.loads(line)
            if proc.poll() is not None:
                break
    finally:
        sel.close()
    stderr_text = proc.stderr.read() if proc.stderr is not None else ""
    raise AssertionError(f"Timed out waiting for ready event; stderr={stderr_text!r}")


def _uds_rpc(sock_path: str, req: dict[str, object]) -> dict[str, object]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(3.0)
        conn.connect(sock_path)
        conn.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))


class LiveIntegrationContractsTests(unittest.TestCase):
    """Covers navigate routes, CDP error safety, notifications, config reload, and MCP UDS."""

    def test_manifest_and_notification_types_contracts(self) -> None:
        manifest = json.loads((_PLUGIN_ROOT / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        by_id = {iface["route_id"]: iface for iface in manifest["interfaces"]}
        self.assertIn("browser-host.navigate-flat", by_id)
        self.assertIn("browser-host.session-navigate", by_id)
        self.assertEqual(by_id["browser-host.navigate-flat"]["method"], "POST")
        self.assertEqual(by_id["browser-host.navigate-flat"]["path"], "/api/plugins/browser-host/navigate")
        self.assertEqual(by_id["browser-host.navigate-flat"]["idempotency"], "not_applicable")
        self.assertEqual(
            by_id["browser-host.session-navigate"]["path"],
            "/api/plugins/browser-host/sessions/{session_id}/navigate",
        )
        self.assertEqual(by_id["browser-host.session-navigate"]["idempotency"], "not_applicable")

        notif_doc = json.loads((_PLUGIN_ROOT / "notification-types.json").read_text(encoding="utf-8"))
        self.assertEqual(notif_doc["schema"], "soiadeck.plugin-notification-types/v1")
        self.assertEqual(notif_doc["plugin_id"], "browser-host")
        self.assertEqual(notif_doc["types"][0]["type_id"], "browser-host.takeover-required")
        self.assertEqual(notif_doc["types"][0]["contribution_id"], "browser-host.takeover")

    def test_null_cdp_error_args_and_input_handler_no_crash(self) -> None:
        null_transport = NullCdpTransport()
        with self.assertRaises(CdpCommandError) as ctx:
            null_transport.call("Runtime.evaluate")
        self.assertEqual(ctx.exception.code, -1)

        registry = SessionRegistry()
        registry.get_or_create("s1", mode="human_takeover")
        fake = _FakeCdpTransport()
        svc = InputControlService(fake, registry)

        fake.fail_next = CdpCommandError("Input.dispatchMouseEvent", -32000, "target closed")
        st, payload = svc.handle_input("s1", {"action": "click", "x": 0.5, "y": 0.5})
        self.assertEqual(st, 502)
        self.assertEqual(payload["code"], "cdp.command_failed")

        fake.fail_next = CdpTimeoutError("timed out")
        st_ctx, payload_ctx = svc.handle_context_menu("s1", {"x": 0.5, "y": 0.5})
        self.assertEqual(st_ctx, 504)
        self.assertEqual(payload_ctx["code"], "cdp.timeout")

        st_paste, payload_paste = svc.handle_input("s1", {"action": "paste", "text": "hello"})
        self.assertEqual(st_paste, 200)
        self.assertEqual(payload_paste["action"], "paste")

    def test_p1_4_navigate_ssrf_and_history_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            engine = BrowserEngine(data_root=root / "engine", search_paths=(), env_path="")
            adapter = BrowserEngineCdpTransport(engine)
            fake = _FakeCdpTransport()
            runtime = BrowserHostP14Runtime(
                fake,
                data_dir=root / "data",
                proxy_token="tok-nav",
                navigate_handler=lambda sid, act, url, w, h: adapter.navigate_session(
                    sid, action=act, url=url, width=w, height=h
                )
                if act == "goto"
                else {"url": "https://example.org/a", "title": "Page A", "can_go_back": False, "can_go_forward": True},
            )
            server, _ = start_p1_4_http_server(runtime, port=0)
            try:
                port = server.server_port
                headers = {"X-SoiaDeck-Proxy-Token": "tok-nav", "Content-Type": "application/json"}

                # SSRF loopback block still returns 403 structured JSON (never 404/503)
                bad_body = json.dumps({"session_id": "s-nav", "action": "goto", "url": "http://127.0.0.1:8080/secret"}).encode()
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                conn.request("POST", "/api/plugins/browser-host/navigate", body=bad_body, headers={**headers, "Content-Length": str(len(bad_body))})
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 403)
                self.assertEqual(data["code"], "browser.url_blocked")

                # Session-scoped back route works and emits can_back/can_forward
                back_body = json.dumps({"action": "back"}).encode()
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                conn.request("POST", "/api/plugins/browser-host/sessions/s-nav/navigate", body=back_body, headers={**headers, "Content-Length": str(len(back_body))})
                resp2 = conn.getresponse()
                ok_data = json.loads(resp2.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp2.status, 200)
                self.assertEqual(ok_data["state"]["url"], "https://example.org/a")
                self.assertTrue(ok_data["state"]["can_forward"])
                self.assertFalse(ok_data["state"]["can_back"])
            finally:
                server.shutdown()
                server.server_close()
                runtime.close()
                engine.stop()

    def test_daemon_http_notification_sink_env_and_payload(self) -> None:
        captured: list[tuple[str, dict[str, object], str]] = []

        class _NotifyHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                del format, args

            def do_POST(self) -> None:  # noqa: N802
                n = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                captured.append((self.path, body, self.headers.get("Authorization") or ""))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _NotifyHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            old_env = {k: os.environ.get(k) for k in ("SOIADECK_NOTIFY_EMIT_URL", "SOIADECK_NOTIFY_RESOLVE_URL", "SOIADECK_NOTIFY_TOKEN")}
            os.environ["SOIADECK_NOTIFY_EMIT_URL"] = f"http://127.0.0.1:{srv.server_port}/api/v1/platform/plugins/notifications/emit"
            os.environ.pop("SOIADECK_NOTIFY_RESOLVE_URL", None)
            os.environ["SOIADECK_NOTIFY_TOKEN"] = "scoped-notify-tok"
            try:
                sink = DaemonHttpNotificationSink.from_env(fail_open=False)
                self.assertIsNotNone(sink)
                bridge = TakeoverNotificationBridge(sink=sink)
                bridge.emit_takeover_required("s-not", reason="manual")
                bridge.resolve_takeover_required("s-not")
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v
        finally:
            srv.shutdown()
            srv.server_close()

        self.assertEqual(len(captured), 2)
        emit_path, emit_body, emit_auth = captured[0]
        self.assertEqual(emit_path, "/api/v1/platform/plugins/notifications/emit")
        self.assertEqual(emit_auth, "Bearer scoped-notify-tok")
        self.assertEqual(
            emit_body,
            {
                "type_id": "browser-host.takeover-required",
                "dedupe_key": "browser-takeover:s-not",
                "resource": {"kind": "session", "id": "s-not"},
                "message_args": {"reason": "manual"},
            },
        )
        res_path, res_body, res_auth = captured[1]
        self.assertEqual(res_path, "/api/v1/platform/plugins/notifications/resolve")
        self.assertEqual(res_auth, "Bearer scoped-notify-tok")
        self.assertEqual(res_body, {"type_id": "browser-host.takeover-required", "dedupe_key": "browser-takeover:s-not"})

    def test_main_subprocess_uds_config_and_notify_bridge(self) -> None:
        received_notifs: list[tuple[str, dict[str, object], str]] = []

        class _HookHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                del format, args

            def do_POST(self) -> None:  # noqa: N802
                n = int(self.headers.get("Content-Length") or "0")
                received_notifs.append((self.path, json.loads(self.rfile.read(n).decode("utf-8")), self.headers.get("Authorization") or ""))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _HookHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        with tempfile.TemporaryDirectory(prefix="sd-bh-int-") as tmp:
            root = Path(tmp)
            cfg_dir = root / "config"
            rt_dir = root / "runtime"
            cfg_dir.mkdir()
            rt_dir.mkdir()
            (cfg_dir / "settings.json").write_text(json.dumps({"proxy_mode": "system"}), encoding="utf-8")
            sock_path = rt_dir / "m.sock"
            port_file = rt_dir / "port.txt"

            env = {
                "PATH": "",
                "HOME": str(root / "home"),
                "PLUGIN_DATA_DIR": str(root / "data"),
                "PLUGIN_CONFIG_DIR": str(cfg_dir),
                "PLUGIN_RUNTIME_DIR": str(rt_dir),
                "PLUGIN_BIND_HOST": "127.0.0.1",
                "PLUGIN_BIND_PORT": "0",
                "PLUGIN_PORT_FILE": str(port_file),
                "PLUGIN_PROXY_TOKEN": "proxy-tok-123",
                "SOIADECK_BROWSER_MCP_SOCKET": str(sock_path),
                "SOIADECK_BROWSER_MCP_BRIDGE_TOKEN": "bridge-tok-456",
                "SOIADECK_NOTIFY_EMIT_URL": f"http://127.0.0.1:{srv.server_port}/api/v1/platform/plugins/notifications/emit",
                "SOIADECK_NOTIFY_TOKEN": "notify-tok-789",
            }
            proc = subprocess.Popen(
                [sys.executable, str(_PLUGIN_ROOT / "backend" / "main.py")],
                cwd=str(_PLUGIN_ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                ready = _read_ready(proc)
                port = int(ready["port"])
                self.assertEqual(str(sock_path), ready["mcp_socket"])
                self.assertTrue(sock_path.exists())
                self.assertEqual(stat.S_IMODE(os.stat(sock_path).st_mode), 0o600)

                # Reject wrong bridge token; accept exact bridge token
                bad_reply = _uds_rpc(
                    str(sock_path),
                    {"session_id": "s1", "agent_id": "a1", "profile_id": "default", "token": "wrong", "method": "tools/list", "params": {}},
                )
                self.assertEqual(bad_reply, {"ok": False, "error": "unauthorized"})

                ok_reply = _uds_rpc(
                    str(sock_path),
                    {"session_id": "s1", "agent_id": "a1", "profile_id": "default", "token": "bridge-tok-456", "method": "tools/list", "params": {}},
                )
                self.assertTrue(ok_reply["ok"])
                tool_names = [t["name"] for t in ok_reply["result"]["tools"]]
                self.assertIn("browser_navigate", tool_names)

                # Config update over /_internal/config applies proxy_mode=direct
                cfg_body = json.dumps({"plugin_id": "browser-host", "settings": {"proxy_mode": "direct"}}).encode()
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                conn.request("POST", "/_internal/config", body=cfg_body, headers={"X-SoiaDeck-Proxy-Token": "proxy-tok-123", "Content-Type": "application/json", "Content-Length": str(len(cfg_body))})
                cfg_resp = json.loads(conn.getresponse().read().decode("utf-8"))
                conn.close()
                self.assertTrue(cfg_resp["ok"])
                self.assertEqual(cfg_resp["applied"]["proxy_mode"], "direct")

                # Control takeover/handback pushes real authenticated notifications
                for action in ("takeover", "handback"):
                    cbody = json.dumps({"session_id": "s-int", "action": action}).encode()
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                    conn.request("POST", "/api/plugins/browser-host/control", body=cbody, headers={"X-SoiaDeck-Proxy-Token": "proxy-tok-123", "Content-Type": "application/json", "Content-Length": str(len(cbody))})
                    self.assertEqual(conn.getresponse().status, 200)
                    conn.close()

                self.assertEqual(len(received_notifs), 2)
                self.assertEqual(received_notifs[0][0], "/api/v1/platform/plugins/notifications/emit")
                self.assertEqual(received_notifs[0][2], "Bearer notify-tok-789")
                self.assertEqual(received_notifs[0][1]["type_id"], "browser-host.takeover-required")
                self.assertEqual(received_notifs[1][0], "/api/v1/platform/plugins/notifications/resolve")
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                    proc.wait(timeout=5.0)
                for p in (proc.stdout, proc.stderr):
                    if p is not None:
                        p.close()
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
