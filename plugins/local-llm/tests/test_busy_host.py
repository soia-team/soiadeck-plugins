"""Behavior under a slow host, upgrade drain limits, ledger faults, and port races."""

from __future__ import annotations

import concurrent.futures
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.adapters import local_inference_http  # noqa: E402
from backend.adapters.process_ledger import ROLE_MODEL, ProcessLedger, ProcessTableError  # noqa: E402
from backend.adapters.write_gate import WriteGate  # noqa: E402
from backend.host.model_upstream import (  # noqa: E402
    ModelNotRunningError,
    ModelUpstream,
    RuntimeUnreadableError,
    Target,
)
from backend.host.runtime_lock import RuntimeLock  # noqa: E402
from backend.runtime_context import RuntimeContext, install  # noqa: E402
from harness import ModelCase, free_port, process_alive, wait_until  # noqa: E402

FAKE = "test-only-gateway-token-0123456789abcdef"


def _listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


class SlowHostInference(ModelCase):
    def setUp(self):
        super().setUp()
        self.port = self.machine.context["gateway_port"]
        token_file = self.machine.plugin / "data/router-inference.token"
        token_file.write_text(FAKE)
        token_file.chmod(0o600)

    def _ask(self, model: str) -> tuple[int, dict]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            body = json.dumps({"model": model, "messages": [{"role": "user", "content": "hi"}]}).encode()
            conn.request(
                "POST",
                "/v1/chat/completions",
                body=body,
                headers={"Authorization": f"Bearer {FAKE}", "Content-Type": "application/json"},
            )
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read().decode())
        finally:
            conn.close()

    def test_twenty_requests_succeed_when_lsof_and_ps_each_take_eight_seconds(self):
        plugin = self.ready("Alpha")
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertEqual(done["state"], "succeeded", done)
        self.assertTrue(wait_until(lambda: _listening(self.port)))

        calls_log = self.machine.commands / "slow_calls.log"
        # Wrap lsof and ps with an 8s sleep only after startup finishes.
        mine = f"/bin/ps axww -o pid=,command= | /usr/bin/grep -F '{self.machine.root}/' | /usr/bin/grep -v grep"
        self.machine.command(
            "ps",
            f'echo ps >> "{calls_log}"\n'
            'sleep 8\n'
            f'case "$*" in "axo pid=,command=") {mine} ;; *) exec /bin/ps "$@";; esac',
        )
        self.machine.command(
            "lsof",
            f'echo lsof >> "{calls_log}"\n'
            'sleep 8\n'
            f"pids=$({mine} | /usr/bin/awk '{{print $1}}' | /usr/bin/paste -sd, -)\n"
            "echo p1; echo f1; echo n127.0.0.1:1; echo TST=LISTEN\n"
            '[ -z "$pids" ] || "$(PATH=/usr/sbin:/usr/bin command -v lsof)" -a -p "$pids" -nP -iTCP -FpnT\ntrue',
        )

        started = time.monotonic()
        for idx in range(20):
            status, body = self._ask("Alpha")
            self.assertEqual(status, 200, (idx, body))
            self.assertEqual(body["choices"][0]["message"]["content"], "hello")
        elapsed = time.monotonic() - started
        recorded = calls_log.read_text().splitlines() if calls_log.exists() else []
        self.assertEqual(recorded.count("lsof"), 1, recorded)
        self.assertEqual(recorded.count("ps"), 1, recorded)
        self.assertLess(elapsed, 45.0, f"expected cached identity check, took {elapsed:.1f}s")

    def test_impostor_replacing_model_is_rejected_immediately(self):
        plugin = self.ready("Alpha")
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertEqual(done["state"], "succeeded", done)
        self.assertTrue(wait_until(lambda: _listening(self.port)))
        self.assertEqual(self._ask("Alpha")[0], 200)

        model_pid = self.seen("Alpha")["pid"]
        model_port = self.rows(plugin)["Alpha"]["port"]
        os.killpg(model_pid, signal.SIGKILL)
        self.assertTrue(wait_until(lambda: not process_alive(model_pid)))

        seen: list[str] = []

        class Impostor(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_POST(self):
                seen.append(self.path)
                raw = b'{"choices":[{"message":{"content":"impostor"}}]}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = ThreadingHTTPServer(("127.0.0.1", model_port), Impostor)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            status, body = self._ask("Alpha")
            self.assertEqual((status, body["error"]["code"]), (404, "provider.model_not_found"))
            self.assertEqual(seen, [])
        finally:
            server.shutdown()
            server.server_close()


class UpstreamDistinction(unittest.TestCase):
    def test_unreadable_retries_and_foreign_process_rejects_immediately(self):
        with tempfile.TemporaryDirectory() as folder:
            serve = mock.Mock()
            guard = mock.Mock()
            guard.verify_model.return_value = None
            upstream = ModelUpstream(serve, RuntimeLock(Path(folder)), guard)
            target = Target("Alpha", 45555, "/models/Alpha", "/models/Alpha", "mlx_lm")

            # Transient unreadable succeeds on retry.
            calls = 0

            def flaky(_targets, *, force, listen_only):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise RuntimeUnreadableError("ports")
                return {target: ((os.getpid(), os.getpgid(0), 1000),)}

            with mock.patch.object(upstream, "_verified_holders", side_effect=flaky):
                upstream.check(target)
            self.assertEqual(calls, 2)

            # Foreign process (verified_holders returns {}) is rejected without retry.
            foreign_calls = 0

            def foreign(_targets, *, force, listen_only):
                nonlocal foreign_calls
                foreign_calls += 1
                return {}

            with mock.patch.object(upstream, "_verified_holders", side_effect=foreign):
                with self.assertRaises(ModelNotRunningError):
                    upstream.check(target, force=True)
            self.assertEqual(foreign_calls, 1)


class UpgradeDrain(ModelCase):
    def setUp(self):
        super().setUp()
        self.port = self.machine.context["gateway_port"]
        token_file = self.machine.plugin / "data/router-inference.token"
        token_file.write_text(FAKE)
        token_file.chmod(0o600)

    def _open_stream(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        self.addCleanup(conn.close)
        body = json.dumps({"model": "Alpha", "messages": [{"role": "user", "content": "hi"}], "stream": True})
        conn.request(
            "POST",
            "/v1/chat/completions",
            body=body,
            headers={"Authorization": f"Bearer {FAKE}", "Content-Type": "application/json"},
        )
        reply = conn.getresponse()
        self.assertIn(b"he", reply.read1(4096))
        return reply

    def test_drain_timeout_forces_exit_after_thirty_seconds(self):
        plugin = self.ready("Alpha", hold=True)
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertEqual(done["state"], "succeeded", done)
        self.assertTrue(wait_until(lambda: _listening(self.port)))

        reply_hung = self._open_stream()
        self.assertTrue(wait_until(lambda: plugin.internal("health")[1]["gateway_streams"] == 1))
        old_pid = plugin.get("/gateway")[1]["pid"]

        release_started = time.monotonic()
        self.assertEqual(plugin.lifecycle("release", 2)[0], 200)
        self.assertFalse(_listening(self.port))

        later = self.machine.start(version="0.1.1", active=False)
        self.assertEqual(later.activate("take_over", 3)[0], 200)
        self.assertEqual(later.get("/gateway")[1]["port"], self.port)

        time.sleep(20.0)
        self.assertTrue(process_alive(old_pid))

        deadline = release_started + 36.0
        self.assertTrue(wait_until(lambda: not process_alive(old_pid), timeout=max(1.0, deadline - time.monotonic())))
        elapsed = time.monotonic() - release_started
        self.assertGreaterEqual(elapsed, 29.0)
        log_text = (self.machine.plugin / "logs/gateway.log").read_text()
        self.assertIn("drain timeout reached, forcing gateway exit", log_text)
        reply_hung.close()

    def test_twenty_second_stream_completes_cleanly_after_release(self):
        plugin = self.ready("Alpha", hold=True)
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertEqual(done["state"], "succeeded", done)
        self.assertTrue(wait_until(lambda: _listening(self.port)))

        reply = self._open_stream()
        self.assertTrue(wait_until(lambda: plugin.internal("health")[1]["gateway_streams"] == 1))
        old_pid = plugin.get("/gateway")[1]["pid"]
        self.assertEqual(plugin.lifecycle("release", 2)[0], 200)
        self.assertFalse(_listening(self.port))

        later = self.machine.start(version="0.1.1", active=False)
        self.assertEqual(later.activate("take_over", 3)[0], 200)
        self.assertEqual(later.get("/gateway")[1]["port"], self.port)

        time.sleep(20.0)
        self.assertTrue(process_alive(old_pid))
        (self.machine.models / "Alpha/go").touch()
        self.assertIn(b"[DONE]", reply.read())
        self.assertTrue(wait_until(lambda: not process_alive(old_pid)))
        self.assertEqual(self.machine.host.of("settle")[-1]["outcome"], "completed")
        log_text = (self.machine.plugin / "logs/gateway.log").read_text()
        self.assertNotIn("drain timeout reached", log_text)


class LedgerFaultTolerance(unittest.TestCase):
    def test_unreadable_ps_keeps_records_and_never_kills_foreign_process(self):
        install(RuntimeContext({"PATH": os.environ["PATH"], "PLUGIN_DATA_DIR": tempfile.gettempdir()}))
        child = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        try:
            with tempfile.TemporaryDirectory() as folder:
                gate = WriteGate()
                gate.open()
                ledger = ProcessLedger(Path(folder) / "owned-processes.json", gate)
                entry = ledger.begin("Alpha", ROLE_MODEL, 45678, ["sleep", "60"])
                with mock.patch("backend.adapters.process_ledger._process_table", side_effect=ProcessTableError("timeout")):
                    unconfirmed = ledger.complete(entry, child.pid)
                self.assertIsNone(unconfirmed.started_at)

                # verified() must not adopt an unconfirmed record.
                self.assertEqual(ledger.verified(), [])
                # tidy() preserves the live unconfirmed record for future checks.
                ledger.tidy()
                self.assertEqual(ledger.read(), [unconfirmed])

                # tidy() leaves all records intact when ps itself times out.
                with mock.patch("backend.adapters.process_ledger._process_table", side_effect=ProcessTableError("timeout")):
                    with self.assertRaises(ProcessTableError):
                        ledger.tidy()
                self.assertEqual(ledger.read(), [unconfirmed])

                # stop() never signals or discards an unconfirmed live process.
                self.assertFalse(ledger.stop(unconfirmed))
                self.assertIsNone(child.poll())
                self.assertEqual(ledger.read(), [unconfirmed])

                # Once the process truly exits, tidy() drops it.
                child.kill()
                child.wait()
                ledger.tidy()
                self.assertEqual(ledger.read(), [])
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


class ProbeDetail(unittest.TestCase):
    def test_probe_json_detail_distinguishes_timeout_and_404(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                if self.path == "/slow":
                    time.sleep(0.5)
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b"{}")
                else:
                    self.send_response(404)
                    self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            self.assertEqual(local_inference_http.probe_json_detail(f"{base}/slow", timeout=0.05), (None, None, "timeout"))
            self.assertEqual(local_inference_http.probe_json_detail(f"{base}/missing", timeout=1.0), (404, None, None))
        finally:
            server.shutdown()
            server.server_close()


class FreePortConcurrency(unittest.TestCase):
    def test_concurrent_free_port_returns_distinct_bases(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            ports = list(pool.map(lambda _i: free_port(), range(24)))
        self.assertEqual(len(ports), len(set(ports)))
        for port in ports:
            self.assertLess(port + 10, 65536)


if __name__ == "__main__":
    unittest.main()
