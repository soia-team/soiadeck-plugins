"""Real macOS xcrun simctl end-to-end verification using an isolated data dir."""

from __future__ import annotations

import base64
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.image_utils import read_png_dimensions


def _list_booted_udids() -> set[str]:
    proc = subprocess.run(
        ["xcrun", "simctl", "list", "devices", "booted", "-j"],
        capture_output=True,
        text=True,
        check=True,
        shell=False,
    )
    doc = json.loads(proc.stdout)
    out: set[str] = set()
    for items in doc.get("devices", {}).values():
        for entry in items:
            if entry.get("state") == "Booted" and entry.get("udid"):
                out.add(str(entry["udid"]))
    return out


def _pick_shutdown_iphone(devices: list[dict]) -> dict | None:
    for item in devices:
        if item.get("device_family") == "iphone" and item.get("state") == "Shutdown" and item.get("is_available"):
            if "iPhone 18 Pro" == item.get("name"):
                return item
    for item in devices:
        if item.get("device_family") == "iphone" and item.get("state") == "Shutdown" and item.get("is_available"):
            return item
    return None


def _uds_call(sock_path: str, payload: dict) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(30.0)
        conn.connect(sock_path)
        conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))


def _has_simctl() -> bool:
    if os.environ.get("CI") == "true" and os.environ.get("SOIADECK_RUN_REAL_SIMCTL_E2E") != "1":
        return False
    if sys.platform != "darwin" or shutil.which("xcrun") is None:
        return False
    try:
        proc = subprocess.run(
            ["xcrun", "--find", "simctl"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


@unittest.skipUnless(_has_simctl(), "requires macOS Xcode simctl")
class TestRealSimctlE2E(unittest.TestCase):
    def test_full_lifecycle_real_simulator(self) -> None:
        initial_booted = _list_booted_udids()
        tmp_dir = tempfile.TemporaryDirectory(prefix="sdm-ios-e2e-")
        data_root = Path(tmp_dir.name)
        port_file = data_root / "runtime" / "port.json"
        proxy_token = "e2e-proxy-token"
        bridge_token = "e2e-mcp-bridge-token"
        env = dict(os.environ)
        env.update(
            {
                "PLUGIN_DATA_DIR": str(data_root),
                "PLUGIN_CONFIG_DIR": str(data_root / "config"),
                "PLUGIN_RUNTIME_DIR": str(data_root / "runtime"),
                "PLUGIN_PORT_FILE": str(port_file),
                "PLUGIN_PROXY_TOKEN": proxy_token,
                "PLUGIN_PARENT_PID": str(os.getpid()),
                "SOIADECK_IOS_SIM_MCP_BRIDGE_TOKEN": bridge_token,
            }
        )
        proc = subprocess.Popen(
            [sys.executable, str(PLUGIN_ROOT / "backend" / "main.py"), "--data-dir", str(data_root), "--port", "0"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
            shell=False,
        )
        target_udid: str | None = None
        try:
            assert proc.stdout is not None
            ready_line = proc.stdout.readline().strip()
            ready = json.loads(ready_line)
            port = int(ready["port"])
            mcp_socket = str(ready["mcp_socket"])

            def _http(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=180.0)
                headers = {"X-SoiaDeck-Proxy-Token": proxy_token}
                raw_body = None
                if body is not None:
                    raw_body = json.dumps(body).encode("utf-8")
                    headers["Content-Type"] = "application/json"
                conn.request(method, path, body=raw_body, headers=headers)
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                conn.close()
                return resp.status, data

            # 1. List real devices and choose a Shutdown iPhone not already booted.
            code, dev_resp = _http("GET", "/api/plugins/ios-simulator/devices?refresh=1")
            self.assertEqual(code, 200)
            self.assertEqual(dev_resp["status"], "ok")
            picked = _pick_shutdown_iphone(dev_resp["devices"])
            if picked is None:
                self.skipTest("No Shutdown iPhone simulator available")
            target_udid = picked["udid"]
            self.assertNotIn(target_udid, initial_booted)

            # 2. Boot simulator via HTTP.
            code, booted_state = _http(
                "POST",
                "/api/plugins/ios-simulator/sessions/e2e-s1/device",
                {"action": "boot", "udid": target_udid, "session_title": "E2E Primary"},
            )
            self.assertEqual(code, 200)
            self.assertEqual(booted_state["pane_state"], "ok")

            # 3. Capture real PNG screenshot and verify clamping <= 1600px.
            code, shot = _http(
                "POST",
                "/api/plugins/ios-simulator/sessions/e2e-s1/capture",
                {"action": "screenshot"},
            )
            self.assertEqual(code, 200)
            png_bytes = base64.b64decode(shot["data_b64"])
            pw, ph = read_png_dimensions(png_bytes)
            self.assertEqual((pw, ph), (shot["width"], shot["height"]))
            self.assertLessEqual(max(pw, ph), 1600)

            # 4. Toggle dark/light appearance and confirm SSE pushes real frame.
            code, dark = _http(
                "POST",
                "/api/plugins/ios-simulator/sessions/e2e-s1/device-action",
                {"action": "appearance", "appearance": "dark"},
            )
            self.assertEqual(code, 200)
            self.assertEqual(dark["appearance"], "dark")

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15.0)
            conn.request(
                "GET",
                "/api/plugins/ios-simulator/sessions/e2e-s1/stream",
                headers={"X-SoiaDeck-Proxy-Token": proxy_token},
            )
            sse_resp = conn.getresponse()
            self.assertEqual(sse_resp.status, 200)
            events: set[str] = set()
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline and not ({"state", "frame"} <= events):
                line = sse_resp.readline().decode("utf-8", errors="ignore")
                if line.startswith("event: "):
                    events.add(line[7:].strip())
            conn.close()
            self.assertIn("state", events)
            self.assertIn("frame", events)

            _http(
                "POST",
                "/api/plugins/ios-simulator/sessions/e2e-s1/device-action",
                {"action": "appearance", "appearance": "light"},
            )

            # 5. Cross-session exclusivity conflict returns 409 busy.
            code, busy = _http(
                "POST",
                "/api/plugins/ios-simulator/sessions/e2e-s2/device",
                {"action": "select", "udid": target_udid, "session_title": "E2E Secondary"},
            )
            self.assertEqual(code, 409)
            self.assertEqual(busy["code"], "ios_simulator.device_busy")

            # 6. Agent MCP screenshot works -> human takeover blocks -> handback restores.
            mcp_shot = _uds_call(
                mcp_socket,
                {
                    "session_id": "e2e-s1",
                    "agent_id": "agent-e2e",
                    "profile_id": "prof-e2e",
                    "token": bridge_token,
                    "method": "tools/call",
                    "params": {"name": "ios_sim_screenshot", "arguments": {}},
                },
            )
            self.assertTrue(mcp_shot["ok"])
            self.assertFalse(mcp_shot["result"]["isError"])

            code, ctrl = _http("POST", "/api/plugins/ios-simulator/sessions/e2e-s1/control", {"action": "takeover"})
            self.assertEqual(code, 200)
            self.assertEqual(ctrl["control_state"], "human_takeover")

            blocked = _uds_call(
                mcp_socket,
                {
                    "session_id": "e2e-s1",
                    "agent_id": "agent-e2e",
                    "profile_id": "prof-e2e",
                    "token": bridge_token,
                    "method": "tools/call",
                    "params": {"name": "ios_sim_screenshot", "arguments": {}},
                },
            )
            self.assertTrue(blocked["ok"])
            self.assertTrue(blocked["result"]["isError"])
            self.assertEqual(
                blocked["result"]["structuredContent"]["error"]["code"],
                "ios_simulator.takeover_required",
            )

            _http("POST", "/api/plugins/ios-simulator/sessions/e2e-s1/control", {"action": "handback"})
            restored = _uds_call(
                mcp_socket,
                {
                    "session_id": "e2e-s1",
                    "agent_id": "agent-e2e",
                    "profile_id": "prof-e2e",
                    "token": bridge_token,
                    "method": "tools/call",
                    "params": {"name": "ios_sim_screenshot", "arguments": {}},
                },
            )
            self.assertTrue(restored["ok"])
            self.assertFalse(restored["result"]["isError"])

            # 7. Real simulator logs query.
            code, logs = _http("GET", "/api/plugins/ios-simulator/sessions/e2e-s1/logs?last=10s&limit=20")
            self.assertEqual(code, 200)
            self.assertTrue(logs["ok"])
            self.assertLessEqual(logs["count"], 20)

            # 8. Explicit shutdown via HTTP.
            code, off_state = _http("POST", "/api/plugins/ios-simulator/sessions/e2e-s1/device", {"action": "shutdown"})
            self.assertEqual(code, 200)
            self.assertEqual(off_state["pane_state"], "off")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5.0)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            if target_udid and target_udid in _list_booted_udids():
                subprocess.run(["xcrun", "simctl", "shutdown", target_udid], check=False, shell=False)
            tmp_dir.cleanup()

        after_booted = _list_booted_udids()
        if target_udid:
            self.assertNotIn(target_udid, after_booted)
        self.assertEqual(after_booted - initial_booted, set())


if __name__ == "__main__":
    unittest.main()
