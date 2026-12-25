"""Pure-stdlib tests for browser-host lazy launch, idle reaping, parent-watch, and process ledger."""

from __future__ import annotations

import hashlib
import http.client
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
import time
import unittest

_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_ROOT))

from backend.browser_engine import BrowserEngine  # noqa: E402
from backend.chromium_discovery import (  # noqa: E402
    MACOS_CHROMIUM_CANDIDATES,
    PATH_BINARY_NAMES,
    scan_chromium_candidates,
)
from backend.process_ledger import (  # noqa: E402
    BROWSER_ENTRY_NAME,
    LEDGER_FILENAME,
    LEDGER_SCHEMA,
    ROLE_BROWSER,
    BrowserProcessLedger,
    argument_tail,
    process_started_at,
)


FAKE_BROWSER_SCRIPT = r"""#!__PYTHON__
import json
import os
import subprocess
import sys
import time

args = sys.argv[1:]
if "--version" in args:
    print("Chromium 159.0.0.0 Synthetic")
    raise SystemExit(0)

if "--remote-debugging-pipe" not in args:
    raise SystemExit(2)

# Spawn a child helper inside the same process group to verify killpg teardown.
helper = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(120)"],
    stdin=subprocess.DEVNULL,
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
)

state_dir = os.environ.get("TMPDIR") or "/tmp"
marker_path = os.path.join(state_dir, "fake-browser-starts.jsonl")
with open(marker_path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({
        "pid": os.getpid(),
        "pgid": os.getpgid(0),
        "helper_pid": helper.pid,
        "argv": args,
    }) + "\n")

buf = bytearray()
ctx_seq = 0
tgt_seq = 0
sid_seq = 0

def write_msg(obj):
    data = json.dumps(obj, separators=(",", ":")).encode("utf-8") + b"\x00"
    view = memoryview(data)
    sent = 0
    while sent < len(data):
        sent += os.write(4, view[sent:])

try:
    while True:
        chunk = os.read(3, 65536)
        if not chunk:
            break
        buf.extend(chunk)
        while b"\x00" in buf:
            idx = buf.index(0)
            raw = bytes(buf[:idx])
            del buf[: idx + 1]
            if not raw:
                continue
            msg = json.loads(raw.decode("utf-8"))
            mid = msg["id"]
            method = msg["method"]
            if method == "Browser.getVersion":
                write_msg({"id": mid, "result": {"product": "Chrome/159.0.0.0", "protocolVersion": "1.3"}})
            elif method == "Target.createBrowserContext":
                ctx_seq += 1
                write_msg({"id": mid, "result": {"browserContextId": f"ctx-{ctx_seq}"}})
            elif method == "Target.createTarget":
                tgt_seq += 1
                write_msg({"id": mid, "result": {"targetId": f"tgt-{tgt_seq}"}})
            elif method == "Target.attachToTarget":
                sid_seq += 1
                write_msg({"id": mid, "result": {"sessionId": f"cdp-{sid_seq}"}})
            elif method == "Page.getNavigationHistory":
                write_msg({"id": mid, "result": {"currentIndex": 0, "entries": [{"id": 1, "url": "about:blank", "title": "Blank"}]}})
            elif method == "Runtime.evaluate":
                write_msg({"id": mid, "result": {"value": ""}})
            else:
                write_msg({"id": mid, "result": {}})
finally:
    if helper.poll() is None:
        helper.terminate()
"""


def _write_exec(path: Path, body: str) -> Path:
    path.write_text(body.replace("__PYTHON__", sys.executable), encoding="utf-8")
    os.chmod(path, stat.S_IRWXU)
    return path


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        proc = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    state = proc.stdout.strip()
    return bool(state) and not state.startswith("Z")


def _wait_gone(pids: list[int], timeout_s: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if all(not _pid_alive(pid) for pid in pids):
            return True
        time.sleep(0.05)
    return all(not _pid_alive(pid) for pid in pids)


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
    err = proc.stderr.read() if proc.stderr is not None else ""
    raise AssertionError(f"Timed out waiting for ready event; stderr={err!r}")


def _uds_rpc(sock_path: str, req: dict[str, object]) -> dict[str, object]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(5.0)
        conn.connect(sock_path)
        conn.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
        return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))


class BrowserHostLifecycleCleanupTests(unittest.TestCase):
    """Covers discovery order, lazy launch, idle reaping, takeover guard, parent watch, and ledger cleanup."""

    def test_discovery_prefers_independent_engines_and_respects_user_configured_path(self) -> None:
        self.assertTrue(MACOS_CHROMIUM_CANDIDATES[-1].endswith("/Google Chrome"))
        self.assertEqual(PATH_BINARY_NAMES[-1], "google-chrome")

        with tempfile.TemporaryDirectory(prefix="sd-disc-") as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            gchrome = _write_exec(bin_dir / "google-chrome", "#!/bin/sh\nexit 0\n")
            chromium = _write_exec(bin_dir / "chromium", "#!/bin/sh\nexit 0\n")
            shell = _write_exec(bin_dir / "chrome-headless-shell", "#!/bin/sh\nexit 0\n")
            custom = _write_exec(Path(tmp) / "user-chrome", "#!/bin/sh\nexit 0\n")

            found = scan_chromium_candidates(
                platform_name="linux",
                search_paths=(),
                env_path=str(bin_dir),
            )
            paths = [item[0] for item in found]
            self.assertEqual(paths[0], str(shell.resolve()))
            self.assertEqual(paths[1], str(chromium.resolve()))
            self.assertEqual(paths[-1], str(gchrome.resolve()))

            # User-configured executable path must always win without being overridden.
            configured = scan_chromium_candidates(
                configured_path=str(custom),
                platform_name="darwin",
                env_path=str(bin_dir),
            )
            self.assertEqual(configured, [(str(custom.resolve()), "configured")])

    def test_lazy_launch_isolated_pgid_and_idle_reaping_respects_sessions_and_takeover(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sd-lazy-") as tmp:
            root = Path(tmp)
            cfg_dir = root / "config"
            rt_dir = root / "runtime"
            data_dir = root / "data"
            tmp_dir = root / "tmp"
            for d in (cfg_dir, rt_dir, data_dir, tmp_dir):
                d.mkdir(parents=True)
            fake_bin = _write_exec(root / "fake-browser", FAKE_BROWSER_SCRIPT)
            (cfg_dir / "settings.json").write_text(
                json.dumps({"browser_executable_path": str(fake_bin)}),
                encoding="utf-8",
            )
            sock_path = rt_dir / "m.sock"
            port_file = rt_dir / "port.txt"
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(root / "home"),
                "TMPDIR": str(tmp_dir),
                "PLUGIN_DATA_DIR": str(data_dir),
                "PLUGIN_CONFIG_DIR": str(cfg_dir),
                "PLUGIN_RUNTIME_DIR": str(rt_dir),
                "PLUGIN_BIND_HOST": "127.0.0.1",
                "PLUGIN_BIND_PORT": "0",
                "PLUGIN_PORT_FILE": str(port_file),
                "PLUGIN_PROXY_TOKEN": "tok-lazy",
                "SOIADECK_BROWSER_MCP_SOCKET": str(sock_path),
                "SOIADECK_BROWSER_MCP_BRIDGE_TOKEN": "bridge-lazy",
            }
            proc = subprocess.Popen(
                [sys.executable, str(_PLUGIN_ROOT / "backend" / "main.py"), "--idle-timeout-s", "0.4"],
                cwd=str(_PLUGIN_ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            starts_file = tmp_dir / "fake-browser-starts.jsonl"
            try:
                ready = _read_ready(proc)
                port = int(ready["port"])
                # Startup must NOT launch the browser eagerly.
                self.assertEqual(ready["health"]["state"], "idle")
                self.assertFalse(starts_file.exists())

                # First real browser use triggers lazy launch.
                opened = _uds_rpc(
                    str(sock_path),
                    {
                        "session_id": "s-lazy",
                        "agent_id": "a1",
                        "profile_id": "default",
                        "token": "bridge-lazy",
                        "method": "tools/call",
                        "params": {"name": "browser_open", "arguments": {"url": "about:blank"}},
                    },
                )
                self.assertTrue(opened["ok"], opened)
                page_id = opened["result"]["structuredContent"]["page_id"]
                records = [json.loads(line) for line in starts_file.read_text(encoding="utf-8").splitlines() if line]
                self.assertGreaterEqual(len(records), 1)
                browser_rec = records[-1]
                browser_pid = int(browser_rec["pid"])
                helper_pid = int(browser_rec["helper_pid"])
                self.assertEqual(int(browser_rec["pgid"]), browser_pid)

                # Ledger must contain the live browser process record.
                ledger_doc = json.loads((data_dir / LEDGER_FILENAME).read_text(encoding="utf-8"))
                self.assertEqual(ledger_doc["schema"], LEDGER_SCHEMA)
                self.assertEqual(ledger_doc["processes"][0]["pid"], browser_pid)
                self.assertEqual(ledger_doc["processes"][0]["role"], ROLE_BROWSER)

                # While session has an open tab, idle reaper must NOT stop the browser.
                time.sleep(0.8)
                self.assertTrue(_pid_alive(browser_pid))

                # Enter human takeover, then close the tab: takeover alone must still prevent idle reaping.
                cbody = json.dumps({"session_id": "s-lazy", "action": "takeover"}).encode("utf-8")
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                conn.request(
                    "POST",
                    "/api/plugins/browser-host/control",
                    body=cbody,
                    headers={
                        "X-SoiaDeck-Proxy-Token": "tok-lazy",
                        "Content-Type": "application/json",
                        "Content-Length": str(len(cbody)),
                    },
                )
                self.assertEqual(conn.getresponse().status, 200)
                conn.close()

                time.sleep(0.8)
                self.assertTrue(_pid_alive(browser_pid))

                # Hand back and close the tab -> browser should be reaped once idle window elapses.
                hbody = json.dumps({"session_id": "s-lazy", "action": "handback"}).encode("utf-8")
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                conn.request(
                    "POST",
                    "/api/plugins/browser-host/control",
                    body=hbody,
                    headers={
                        "X-SoiaDeck-Proxy-Token": "tok-lazy",
                        "Content-Type": "application/json",
                        "Content-Length": str(len(hbody)),
                    },
                )
                self.assertEqual(conn.getresponse().status, 200)
                conn.close()

                closed = _uds_rpc(
                    str(sock_path),
                    {
                        "session_id": "s-lazy",
                        "agent_id": "a1",
                        "profile_id": "default",
                        "token": "bridge-lazy",
                        "method": "tools/call",
                        "params": {"name": "browser_close", "arguments": {"page_id": page_id}},
                    },
                )
                self.assertTrue(closed["ok"], closed)

                self.assertTrue(_wait_gone([browser_pid, helper_pid], timeout_s=5.0))
                ledger_deadline = time.monotonic() + 3.0
                ledger_after: dict[str, object] = {}
                while time.monotonic() < ledger_deadline:
                    ledger_after = json.loads((data_dir / LEDGER_FILENAME).read_text(encoding="utf-8"))
                    if ledger_after.get("processes") == []:
                        break
                    time.sleep(0.05)
                self.assertEqual(ledger_after.get("processes"), [])
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                    proc.wait(timeout=5.0)
                for p in (proc.stdout, proc.stderr):
                    if p is not None:
                        p.close()

    def test_parent_sigkill_triggers_plugin_and_browser_group_exit_within_10s(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sd-parent-") as tmp:
            root = Path(tmp)
            cfg_dir = root / "config"
            rt_dir = root / "runtime"
            data_dir = root / "data"
            tmp_dir = root / "tmp"
            for d in (cfg_dir, rt_dir, data_dir, tmp_dir):
                d.mkdir(parents=True)
            fake_bin = _write_exec(root / "fake-browser", FAKE_BROWSER_SCRIPT)
            (cfg_dir / "settings.json").write_text(
                json.dumps({"browser_executable_path": str(fake_bin)}),
                encoding="utf-8",
            )
            sock_path = rt_dir / "m.sock"
            port_file = rt_dir / "port.txt"
            info_file = root / "parent-info.json"

            # Simulated host parent spawns main.py in its own session (just like PluginProcessSupervisor).
            parent_code = (
                "import json, os, selectors, subprocess, sys, time\n"
                "env = dict(os.environ)\n"
                "env['PLUGIN_PARENT_PID'] = str(os.getpid())\n"
                "child = subprocess.Popen([sys.executable, sys.argv[1]], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, start_new_session=True)\n"
                "sel = selectors.DefaultSelector()\n"
                "sel.register(child.stdout, selectors.EVENT_READ)\n"
                "line = ''\n"
                "deadline = time.monotonic() + 8.0\n"
                "while time.monotonic() < deadline:\n"
                "    if sel.select(timeout=0.1):\n"
                "        line = child.stdout.readline()\n"
                "        if line:\n"
                "            break\n"
                "ready = json.loads(line)\n"
                "with open(sys.argv[2], 'w', encoding='utf-8') as fh:\n"
                "    json.dump({'parent_pid': os.getpid(), 'plugin_pid': child.pid, 'ready': ready}, fh)\n"
                "time.sleep(120)\n"
            )
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(root / "home"),
                "TMPDIR": str(tmp_dir),
                "PLUGIN_DATA_DIR": str(data_dir),
                "PLUGIN_CONFIG_DIR": str(cfg_dir),
                "PLUGIN_RUNTIME_DIR": str(rt_dir),
                "PLUGIN_BIND_HOST": "127.0.0.1",
                "PLUGIN_BIND_PORT": "0",
                "PLUGIN_PORT_FILE": str(port_file),
                "PLUGIN_PROXY_TOKEN": "tok-parent",
                "SOIADECK_BROWSER_MCP_SOCKET": str(sock_path),
                "SOIADECK_BROWSER_MCP_BRIDGE_TOKEN": "bridge-parent",
            }
            parent_proc = subprocess.Popen(
                [sys.executable, "-c", parent_code, str(_PLUGIN_ROOT / "backend" / "main.py"), str(info_file)],
                cwd=str(_PLUGIN_ROOT),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            plugin_pid: int | None = None
            browser_pid: int | None = None
            helper_pid: int | None = None
            try:
                deadline = time.monotonic() + 8.0
                while not info_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(info_file.exists(), "simulated parent failed to start plugin")
                info = json.loads(info_file.read_text(encoding="utf-8"))
                plugin_pid = int(info["plugin_pid"])

                # Trigger lazy browser launch via UDS tool call.
                opened = _uds_rpc(
                    str(sock_path),
                    {
                        "session_id": "s-parent",
                        "agent_id": "a1",
                        "profile_id": "default",
                        "token": "bridge-parent",
                        "method": "tools/call",
                        "params": {"name": "browser_open", "arguments": {"url": "about:blank"}},
                    },
                )
                self.assertTrue(opened["ok"], opened)
                starts_file = tmp_dir / "fake-browser-starts.jsonl"
                browser_rec = json.loads(starts_file.read_text(encoding="utf-8").splitlines()[-1])
                browser_pid = int(browser_rec["pid"])
                helper_pid = int(browser_rec["helper_pid"])
                self.assertTrue(_pid_alive(plugin_pid))
                self.assertTrue(_pid_alive(browser_pid))
                self.assertTrue(_pid_alive(helper_pid))

                # Force-kill the simulated host parent and verify plugin + browser group exit within 10s.
                os.kill(parent_proc.pid, signal.SIGKILL)
                parent_proc.wait(timeout=3.0)
                self.assertTrue(
                    _wait_gone([plugin_pid, browser_pid, helper_pid], timeout_s=10.0),
                    f"orphan remained: plugin={_pid_alive(plugin_pid)} browser={_pid_alive(browser_pid)} helper={_pid_alive(helper_pid)}",
                )
            finally:
                if parent_proc.poll() is None:
                    parent_proc.kill()
                    parent_proc.wait(timeout=2.0)
                for pid in (plugin_pid, browser_pid, helper_pid):
                    if pid and _pid_alive(pid):
                        try:
                            os.killpg(pid, signal.SIGKILL)
                        except OSError:
                            pass

    def test_stale_ledger_cleanup_verifies_start_time_and_argv_without_touching_unrelated(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sd-stale-") as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir()
            ledger = BrowserProcessLedger(data_dir)

            stale_argv = [sys.executable, "-c", "import time; time.sleep(120)", "--marker=stale-owned-browser"]
            unrelated_argv = [sys.executable, "-c", "import time; time.sleep(120)", "--marker=unrelated-browser"]

            stale_proc = subprocess.Popen(stale_argv, start_new_session=True)
            unrelated_proc = subprocess.Popen(unrelated_argv, start_new_session=True)
            try:
                stale_started = process_started_at(stale_proc.pid)
                unrelated_started = process_started_at(unrelated_proc.pid)
                self.assertIsNotNone(stale_started)
                self.assertIsNotNone(unrelated_started)
                assert stale_started is not None and unrelated_started is not None

                stale_tail = argument_tail(stale_argv)
                unrelated_tail = argument_tail(unrelated_argv)
                doc = {
                    "schema": LEDGER_SCHEMA,
                    "processes": [
                        {
                            "name": BROWSER_ENTRY_NAME,
                            "role": ROLE_BROWSER,
                            "pid": stale_proc.pid,
                            "started_at": stale_started,
                            "argv_tail_sha256": hashlib.sha256(stale_tail).hexdigest(),
                            "argv_tail_length": len(stale_tail),
                            "recorded_at": int(time.time()),
                        },
                        # Deliberately wrong start_time for unrelated_proc: must NEVER be signalled.
                        {
                            "name": "browser-mismatched-start",
                            "role": ROLE_BROWSER,
                            "pid": unrelated_proc.pid,
                            "started_at": unrelated_started - 30,
                            "argv_tail_sha256": hashlib.sha256(unrelated_tail).hexdigest(),
                            "argv_tail_length": len(unrelated_tail),
                            "recorded_at": int(time.time()),
                        },
                    ],
                }
                ledger_path = data_dir / LEDGER_FILENAME
                ledger_path.write_text(json.dumps(doc), encoding="utf-8")
                os.chmod(ledger_path, 0o600)

                stopped = ledger.cleanup_stale_browser_processes(grace_s=1.0)
                self.assertEqual(stopped, 1)
                self.assertTrue(_wait_gone([stale_proc.pid], timeout_s=3.0))
                self.assertTrue(_pid_alive(unrelated_proc.pid))
            finally:
                for p in (stale_proc, unrelated_proc):
                    if p.poll() is None:
                        try:
                            os.killpg(p.pid, signal.SIGKILL)
                        except OSError:
                            pass
                        p.wait(timeout=2.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
