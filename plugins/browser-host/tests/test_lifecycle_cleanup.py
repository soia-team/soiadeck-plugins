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
import threading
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


def _http_get(port: int, path: str, token: str) -> tuple[int, dict[str, object]]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        conn.request("GET", path, headers={"X-SoiaDeck-Proxy-Token": token})
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        return resp.status, json.loads(body) if body else {}
    finally:
        conn.close()


def _http_post(port: int, path: str, token: str, payload: dict[str, object]) -> tuple[int, dict[str, object]]:
    raw = json.dumps(payload).encode("utf-8")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        conn.request(
            "POST",
            path,
            body=raw,
            headers={
                "X-SoiaDeck-Proxy-Token": token,
                "Content-Type": "application/json",
                "Content-Length": str(len(raw)),
            },
        )
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        return resp.status, json.loads(body) if body else {}
    finally:
        conn.close()


def _spawn_orphan_group(argv: list[str]) -> int:
    """Spawn a detached process group whose parent exits immediately so its ppid becomes 1."""
    spawner = (
        "import json, subprocess, sys\n"
        "p = subprocess.Popen(json.loads(sys.argv[1]), stdin=subprocess.DEVNULL, "
        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)\n"
        "print(p.pid, flush=True)\n"
    )
    out = subprocess.check_output([sys.executable, "-c", spawner, json.dumps(argv)], text=True).strip()
    pid = int(out)
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        proc = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, check=False)
        if proc.stdout.strip() == "1":
            break
        time.sleep(0.05)
    return pid


class BrowserHostLifecycleCleanupTests(unittest.TestCase):
    """Covers discovery order, lazy launch, idle reaping, takeover/viewer guards, lock safety, parent watch, and ledger cleanup."""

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

            configured = scan_chromium_candidates(
                configured_path=str(custom),
                platform_name="darwin",
                env_path=str(bin_dir),
            )
            self.assertEqual(configured, [(str(custom.resolve()), "configured")])

    def test_lazy_launch_health_probes_do_not_prevent_idle_reaping(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sd-lazy-hc-") as tmp:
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
                [
                    sys.executable,
                    str(_PLUGIN_ROOT / "backend" / "main.py"),
                    "--idle-timeout-s",
                    "0.5",
                    "--session-idle-timeout-s",
                    "60.0",
                ],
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
                self.assertEqual(ready["health"]["state"], "idle")
                self.assertFalse(starts_file.exists())

                # Idle health & runtime-status endpoints must report healthy (HTTP 200, non-degraded).
                for probe_path in (
                    "/_internal/health",
                    "/health",
                    "/api/plugins/browser-host/health",
                    "/api/plugins/browser-host/runtime-status",
                ):
                    code, payload = _http_get(port, probe_path, "tok-lazy")
                    self.assertEqual(code, 200)
                    self.assertEqual(payload.get("state"), "idle")

                # Trigger lazy browser launch, then close the page so no tabs remain.
                opened = _uds_rpc(
                    str(sock_path),
                    {
                        "session_id": "s-hc",
                        "agent_id": "a1",
                        "profile_id": "default",
                        "token": "bridge-lazy",
                        "method": "tools/call",
                        "params": {"name": "browser_open", "arguments": {"url": "about:blank"}},
                    },
                )
                self.assertTrue(opened["ok"], opened)
                page_id = opened["result"]["structuredContent"]["page_id"]
                browser_rec = json.loads(starts_file.read_text(encoding="utf-8").splitlines()[-1])
                browser_pid = int(browser_rec["pid"])
                helper_pid = int(browser_rec["helper_pid"])
                self.assertEqual(int(browser_rec["pgid"]), browser_pid)

                closed = _uds_rpc(
                    str(sock_path),
                    {
                        "session_id": "s-hc",
                        "agent_id": "a1",
                        "profile_id": "default",
                        "token": "bridge-lazy",
                        "method": "tools/call",
                        "params": {"name": "browser_close", "arguments": {"page_id": page_id}},
                    },
                )
                self.assertTrue(closed["ok"], closed)

                # Continuously poll all health endpoints faster than idle-timeout-s: browser MUST still be reaped.
                deadline = time.monotonic() + 4.0
                while time.monotonic() < deadline and _pid_alive(browser_pid):
                    for probe_path in (
                        "/_internal/health",
                        "/health",
                        "/api/plugins/browser-host/health",
                        "/api/plugins/browser-host/runtime-status",
                    ):
                        code, _ = _http_get(port, probe_path, "tok-lazy")
                        self.assertEqual(code, 200)
                    time.sleep(0.1)

                self.assertTrue(_wait_gone([browser_pid, helper_pid], timeout_s=3.0))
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

    def test_abandoned_open_tabs_reaped_after_session_idle_unless_viewed_or_takeover(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sd-sess-idle-") as tmp:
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
                "PLUGIN_PROXY_TOKEN": "tok-sess",
                "SOIADECK_BROWSER_MCP_SOCKET": str(sock_path),
                "SOIADECK_BROWSER_MCP_BRIDGE_TOKEN": "bridge-sess",
            }
            proc = subprocess.Popen(
                [
                    sys.executable,
                    str(_PLUGIN_ROOT / "backend" / "main.py"),
                    "--idle-timeout-s",
                    "0.3",
                    "--session-idle-timeout-s",
                    "0.9",
                ],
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

                # Open a tab and leave it open (simulating an agent that never closed its page).
                opened = _uds_rpc(
                    str(sock_path),
                    {
                        "session_id": "s-abandoned",
                        "agent_id": "a1",
                        "profile_id": "default",
                        "token": "bridge-sess",
                        "method": "tools/call",
                        "params": {"name": "browser_open", "arguments": {"url": "about:blank"}},
                    },
                )
                self.assertTrue(opened["ok"], opened)
                rec1 = json.loads(starts_file.read_text(encoding="utf-8").splitlines()[-1])
                pid1, helper1 = int(rec1["pid"]), int(rec1["helper_pid"])

                # Past short idle window (0.3s) with open tab: must STILL be alive.
                time.sleep(0.45)
                self.assertTrue(_pid_alive(pid1))

                # Past long session-idle window (0.9s) with no viewer and no takeover: tab closed & browser reaped.
                self.assertTrue(_wait_gone([pid1, helper1], timeout_s=4.0))

                # Re-open a tab and enter human takeover: must NOT be reaped even past session-idle window.
                opened2 = _uds_rpc(
                    str(sock_path),
                    {
                        "session_id": "s-takeover",
                        "agent_id": "a1",
                        "profile_id": "default",
                        "token": "bridge-sess",
                        "method": "tools/call",
                        "params": {"name": "browser_open", "arguments": {"url": "about:blank"}},
                    },
                )
                self.assertTrue(opened2["ok"], opened2)
                rec2 = json.loads(starts_file.read_text(encoding="utf-8").splitlines()[-1])
                pid2 = int(rec2["pid"])
                code, _ = _http_post(
                    port,
                    "/api/plugins/browser-host/control",
                    "tok-sess",
                    {"session_id": "s-takeover", "action": "takeover"},
                )
                self.assertEqual(code, 200)
                time.sleep(1.3)
                self.assertTrue(_pid_alive(pid2))

                # Handback, then open an SSE stream subscriber (viewer watching): still must NOT be reaped.
                code, _ = _http_post(
                    port,
                    "/api/plugins/browser-host/control",
                    "tok-sess",
                    {"session_id": "s-takeover", "action": "handback"},
                )
                self.assertEqual(code, 200)
                stream_conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
                stream_resp = None
                try:
                    stream_conn.request(
                        "GET",
                        "/api/plugins/browser-host/sessions/s-takeover/stream",
                        headers={"X-SoiaDeck-Proxy-Token": "tok-sess"},
                    )
                    stream_resp = stream_conn.getresponse()
                    self.assertEqual(stream_resp.status, 200)
                    time.sleep(1.3)
                    self.assertTrue(_pid_alive(pid2))
                finally:
                    if stream_resp is not None:
                        stream_resp.close()
                    stream_conn.close()

                # Once viewer disconnects and session-idle elapses, browser is reaped.
                self.assertTrue(_wait_gone([pid2], timeout_s=4.0))
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                    proc.wait(timeout=5.0)
                for p in (proc.stdout, proc.stderr):
                    if p is not None:
                        p.close()

    def test_reap_if_idle_and_open_tab_are_serialized_without_killing_new_tab(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sd-race-") as tmp:
            root = Path(tmp)
            fake_bin = _write_exec(root / "fake-browser", FAKE_BROWSER_SCRIPT)
            engine = BrowserEngine(
                data_root=root / "data",
                configured_executable=str(fake_bin),
                idle_timeout_s=0.05,
                session_idle_timeout_s=60.0,
            )
            try:
                engine.start()
                self.assertTrue(engine.is_running())
                # While another thread holds _open_tab_lock (simulating an in-flight open_tab), reap_if_idle must yield.
                held = threading.Event()
                release = threading.Event()

                def _hold_open_lock() -> None:
                    with engine._open_tab_lock:
                        held.set()
                        release.wait(5.0)

                holder = threading.Thread(target=_hold_open_lock, daemon=True)
                holder.start()
                self.assertTrue(held.wait(2.0))
                try:
                    reaped = engine.reap_if_idle(now=time.monotonic() + 999.0)
                    self.assertFalse(reaped)
                    self.assertTrue(engine.is_running())
                finally:
                    release.set()
                    holder.join(timeout=2.0)

                # Concurrent reap_if_idle + open_tab must never leave an opened tab attached to a dead browser.
                errors: list[Exception] = []
                opened_tabs: list[object] = []
                barrier = threading.Barrier(2)

                def _reaper() -> None:
                    barrier.wait()
                    try:
                        engine.reap_if_idle(now=time.monotonic() + 999.0)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(exc)

                def _opener() -> None:
                    barrier.wait()
                    try:
                        tab = engine.open_tab("s-race", url="about:blank")
                        opened_tabs.append(tab)
                    except Exception as exc:  # noqa: BLE001
                        errors.append(exc)

                t1 = threading.Thread(target=_reaper)
                t2 = threading.Thread(target=_opener)
                t1.start()
                t2.start()
                t1.join(timeout=8.0)
                t2.join(timeout=8.0)
                self.assertEqual(errors, [])
                self.assertEqual(len(opened_tabs), 1)
                self.assertTrue(engine.is_running())
                self.assertTrue(engine.has_active_sessions())
            finally:
                engine.stop()

    def test_hard_shutdown_deadline_kills_browser_group_without_acquiring_wedged_lock(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sd-hard-lock-") as tmp:
            root = Path(tmp)
            tmp_dir = root / "tmp"
            data_dir = root / "data"
            tmp_dir.mkdir()
            data_dir.mkdir()
            fake_bin = _write_exec(root / "fake-browser", FAKE_BROWSER_SCRIPT)
            info_file = root / "wedged-info.json"

            # Subprocess acquires engine._lock permanently on a worker thread, then triggers the hard deadline path.
            worker_code = (
                "import json, os, signal, sys, threading, time\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, sys.argv[1])\n"
                "from backend.browser_engine import BrowserEngine\n"
                "engine = BrowserEngine(data_root=Path(sys.argv[2]), configured_executable=sys.argv[3])\n"
                "engine.start()\n"
                "locked = threading.Event()\n"
                "def _wedge():\n"
                "    engine._lock.acquire()\n"
                "    locked.set()\n"
                "    time.sleep(120)\n"
                "threading.Thread(target=_wedge, daemon=True).start()\n"
                "locked.wait(2.0)\n"
                "Path(sys.argv[4]).write_text(json.dumps({'pid': os.getpid(), 'browser_pid': engine._active_browser_pid}), encoding='utf-8')\n"
                "def _graceful():\n"
                "    engine.stop()\n"
                "def _hard_deadline():\n"
                "    time.sleep(0.4)\n"
                "    engine.force_kill_browser_group_nowait()\n"
                "    os._exit(0)\n"
                "threading.Thread(target=_graceful, daemon=True).start()\n"
                "threading.Thread(target=_hard_deadline, daemon=True).start()\n"
                "time.sleep(30)\n"
            )
            env = dict(os.environ)
            env["TMPDIR"] = str(tmp_dir)
            proc = subprocess.Popen(
                [sys.executable, "-c", worker_code, str(_PLUGIN_ROOT), str(data_dir), str(fake_bin), str(info_file)],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            browser_pid = None
            helper_pid = None
            try:
                deadline = time.monotonic() + 8.0
                while not info_file.exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertTrue(info_file.exists())
                info = json.loads(info_file.read_text(encoding="utf-8"))
                browser_pid = int(info["browser_pid"])
                starts = json.loads((tmp_dir / "fake-browser-starts.jsonl").read_text(encoding="utf-8").splitlines()[-1])
                helper_pid = int(starts["helper_pid"])
                self.assertTrue(_wait_gone([proc.pid, browser_pid, helper_pid], timeout_s=5.0))
                self.assertEqual(proc.wait(timeout=2.0), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=2.0)
                for pid in (browser_pid, helper_pid):
                    if pid and _pid_alive(pid):
                        try:
                            os.killpg(pid, signal.SIGKILL)
                        except OSError:
                            pass

    def _run_parent_sigkill_case(self, *, pass_parent_pid_env: bool) -> None:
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

            set_env_line = (
                "env['PLUGIN_PARENT_PID'] = str(os.getpid())\n"
                if pass_parent_pid_env
                else "env.pop('PLUGIN_PARENT_PID', None)\n"
            )
            parent_code = (
                "import json, os, selectors, subprocess, sys, time\n"
                "env = dict(os.environ)\n"
                + set_env_line
                + "child = subprocess.Popen([sys.executable, sys.argv[1]], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, start_new_session=True)\n"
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

    def test_parent_sigkill_triggers_plugin_and_browser_group_exit_within_10s(self) -> None:
        self._run_parent_sigkill_case(pass_parent_pid_env=True)

    def test_parent_sigkill_without_plugin_parent_pid_env_still_exits_within_10s(self) -> None:
        self._run_parent_sigkill_case(pass_parent_pid_env=False)

    def test_stale_ledger_cleanup_requires_orphan_ppid_and_matching_identity(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sd-stale-") as tmp:
            data_dir = Path(tmp) / "data"
            data_dir.mkdir()
            ledger = BrowserProcessLedger(data_dir)

            stale_argv = [sys.executable, "-c", "import time; time.sleep(120)", "--marker=stale-owned-browser"]
            live_parent_argv = [sys.executable, "-c", "import time; time.sleep(120)", "--marker=live-parent-browser"]
            unrelated_argv = [sys.executable, "-c", "import time; time.sleep(120)", "--marker=unrelated-browser"]

            orphan_pid = _spawn_orphan_group(stale_argv)
            live_parent_proc = subprocess.Popen(live_parent_argv, start_new_session=True)
            unrelated_proc = subprocess.Popen(unrelated_argv, start_new_session=True)
            try:
                orphan_started = process_started_at(orphan_pid)
                live_started = process_started_at(live_parent_proc.pid)
                unrelated_started = process_started_at(unrelated_proc.pid)
                self.assertIsNotNone(orphan_started)
                self.assertIsNotNone(live_started)
                self.assertIsNotNone(unrelated_started)
                assert orphan_started is not None and live_started is not None and unrelated_started is not None

                stale_tail = argument_tail(stale_argv)
                live_tail = argument_tail(live_parent_argv)
                unrelated_tail = argument_tail(unrelated_argv)
                doc = {
                    "schema": LEDGER_SCHEMA,
                    "processes": [
                        # Orphan (ppid == 1) with matching identity: MUST be stopped.
                        {
                            "name": f"{BROWSER_ENTRY_NAME}-orphan",
                            "role": ROLE_BROWSER,
                            "pid": orphan_pid,
                            "started_at": orphan_started,
                            "argv_tail_sha256": hashlib.sha256(stale_tail).hexdigest(),
                            "argv_tail_length": len(stale_tail),
                            "recorded_at": int(time.time()),
                        },
                        # Live parent (ppid != 1) with matching identity: MUST NOT be stopped.
                        {
                            "name": f"{BROWSER_ENTRY_NAME}-live-parent",
                            "role": ROLE_BROWSER,
                            "pid": live_parent_proc.pid,
                            "started_at": live_started,
                            "argv_tail_sha256": hashlib.sha256(live_tail).hexdigest(),
                            "argv_tail_length": len(live_tail),
                            "recorded_at": int(time.time()),
                        },
                        # Wrong start_time: MUST NOT be stopped.
                        {
                            "name": f"{BROWSER_ENTRY_NAME}-mismatched-start",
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
                self.assertTrue(_wait_gone([orphan_pid], timeout_s=3.0))
                self.assertTrue(_pid_alive(live_parent_proc.pid))
                self.assertTrue(_pid_alive(unrelated_proc.pid))
            finally:
                if _pid_alive(orphan_pid):
                    try:
                        os.killpg(orphan_pid, signal.SIGKILL)
                    except OSError:
                        pass
                for p in (live_parent_proc, unrelated_proc):
                    if p.poll() is None:
                        try:
                            os.killpg(p.pid, signal.SIGKILL)
                        except OSError:
                            pass
                        p.wait(timeout=2.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
