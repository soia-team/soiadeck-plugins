"""What agents may reach through the gateway, who decides, and what happens to its port."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.adapters.gateway_credential import GatewayCredential  # noqa: E402
from backend.host.model_upstream import Target, serves  # noqa: E402
from harness import CONTROL_TOKEN, ModelCase, process_alive, wait_until  # noqa: E402

FAKE = "test-only-gateway-token-0123456789abcdef"
UNAVAILABLE = (503, {"error": {"code": "storage.control_unavailable", "retryable": True}})


def listening(port: int) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


class GatewayCase(ModelCase):
    def setUp(self):
        super().setUp()
        self.port = self.machine.context["gateway_port"]
        self.host = self.machine.host
        self.token_file = self.machine.plugin / "data/router-inference.token"
        self.token_file.write_text(FAKE)
        self.token_file.chmod(0o600)

    def call(self, method: str, path: str, body: object = None, *, token: str | None = FAKE, port: int | None = None, **headers):
        """Return (status, headers, document or text)."""
        connection = http.client.HTTPConnection("127.0.0.1", port or self.port, timeout=30)
        try:
            sent = {"Authorization": f"Bearer {token}"} if token is not None else {}
            sent.update({name.replace("_", "-"): value for name, value in headers.items()})
            raw = None
            if body is not None:
                raw = body if isinstance(body, bytes) else json.dumps(body).encode()
                sent.setdefault("Content-Type", "application/json")
            connection.request(method, path, body=raw, headers=sent)
            reply = connection.getresponse()
            text = reply.read().decode()
        finally:
            connection.close()
        try:
            return reply.status, reply.headers, json.loads(text)
        except ValueError:
            return reply.status, reply.headers, text

    def ask(self, model: object, *, port: int | None = None, token: str | None = FAKE, headers: dict | None = None, **fields):
        body = {"model": model, "messages": [{"role": "user", "content": "hi"}], **fields}
        return self.call("POST", "/v1/chat/completions", body, port=port, token=token, **(headers or {}))

    def error(self, answer) -> tuple[int, str]:
        return answer[0], answer[2]["error"]["code"]

    def requests(self, name: str) -> list[dict]:
        log = self.machine.models / name / "requests.log"
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def started(self, *names: str, **behaviour):
        plugin = self.ready(*names, **behaviour)
        done = plugin.finished(plugin.post("/models/start", {"config": names[0]}))
        self.assertEqual(done["state"], "succeeded", done)
        self.assertTrue(wait_until(lambda: listening(self.port)))
        return plugin

    def gateway(self, plugin) -> dict:
        status, document = plugin.get("/gateway")
        self.assertEqual(status, 200, document)
        return document


class Models(GatewayCase):
    def test_a_request_reaches_only_the_model_its_port_was_started_for(self):
        for name in ("Alpha", "Beta"):
            (self.machine.add_model(name) / "code.py").write_text("pass\n")
        alpha, beta = self.machine.models / "Alpha", self.machine.models / "Beta"
        plugin = self.machine.start()
        plugin.rescanned_models()
        allow = {"name": "Alpha", "enabled": True, "high_risk_confirmed": True}
        self.assertEqual(plugin.post("/models/trust-remote-code", allow)[0], 200)
        self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))["state"], "succeeded")
        self.assertIn("--trust-remote-code", self.seen("Alpha")["argv"])

        outside = self.machine.root / "elsewhere"
        others = ["Beta", str(beta), "org/Beta", "mlx-community/Alpha", "alpha", "Alph", "default_model", str(outside)]
        others += [f"{alpha}/", f"{alpha}/../Beta", "../Alpha", "Alpha ", str(alpha.parent)]
        for model in others:
            with self.subTest(model):
                answer = self.ask(model)
                self.assertEqual(self.error(answer), (404, "provider.model_not_found"), answer)
        for model in ("", None, 7, ["Alpha"], {"id": "Alpha"}, "a\nb", "x" * 2000):
            with self.subTest(str(model)[:20]):
                self.assertEqual(self.error(self.ask(model)), (400, "request.invalid_body"))
        for field in ("draft_model", "adapters", "adapter", "adapter_path", "model_path"):
            with self.subTest(field):
                answer = self.ask("Alpha", **{field: str(beta)})
                self.assertEqual(self.error(answer), (400, "request.invalid_body"))
                self.assertEqual(answer[2]["error"]["param"], field)
        self.assertEqual(self.requests("Alpha"), [])
        self.assertEqual(self.host.of("admit"), [])
        self.assertIn(("denied", "Beta"), {(row["outcome"], row["model"]) for row in self.host.of("audit") if "outcome" in row and "model" in row})

        twice = b'{"model": "Alpha", "messages": [], "model": "Beta"}'
        self.assertEqual(self.error(self.call("POST", "/v1/chat/completions", twice)), (404, "provider.model_not_found"))
        twice = b'{"model": "Beta", "messages": [], "model": "Alpha"}'
        self.assertEqual(self.call("POST", "/v1/chat/completions", twice)[0], 200)
        for model in ("Alpha", str(alpha)):
            self.assertEqual(self.ask(model)[2]["choices"][0]["message"]["content"], "hello")
        self.assertEqual({row["model"] for row in self.requests("Alpha")}, {str(alpha)})

        # Another configuration that points at the same port must not get there either.
        self.edit_configuration("Beta", port=self.rows(plugin)["Alpha"]["port"])
        answer = self.ask("Beta")
        self.assertEqual((self.error(answer), answer[2]["error"]["details"]["reason"]), ((404, "provider.model_not_found"), "not_running"))
        self.assertEqual(len(self.requests("Alpha")), 3)
        listed = self.call("GET", "/v1/models", token=None)[2]["data"]
        self.assertEqual([row["id"] for row in listed], [str(alpha)])

    def test_the_plugins_own_chat_goes_the_same_way_and_without_a_gateway_checks_the_same(self):
        plugin = self.started("Alpha", "Beta")
        rows = self.rows(plugin)
        body = {"model": "Alpha", "messages": [{"role": "user", "content": "hi"}], "runtime_generation": rows["Alpha"]["runtime_generation"]}

        def chat(number: int, **changes):
            return plugin.post("/chat", {**body, "client_message_id": f"cm_{number:032x}", **changes}, key=None)

        status, answer = chat(1)
        self.assertEqual((status, answer["route"]), (200, {"via": "router", "port": self.port}))
        self.host.refusals["admit"] = UNAVAILABLE
        status, answer = chat(2)
        self.assertEqual((status, answer["error"]["details"]["http_status"]), (502, 503))
        self.assertEqual(answer["error"]["details"]["gateway_code"], "storage.control_unavailable")
        self.assertEqual(len(self.requests("Alpha")), 1)

        generation = self.gateway(plugin)["runtime_generation"]
        plugin.finished(plugin.post("/gateway/stop", {"runtime_generation": generation}))
        status, answer = chat(3)
        self.assertEqual((status, answer["route"]), (200, {"via": "direct", "port": rows["Alpha"]["port"]}))
        self.edit_configuration("Beta", port=rows["Alpha"]["port"])
        for number, model in enumerate(("Beta", str(self.machine.models / "Beta"), "org/other"), 4):
            status, answer = chat(number, model=model)
            self.assertIn(status, (400, 409), answer)
        self.assertEqual(len(self.requests("Alpha")), 2)

    def test_a_shared_engine_is_not_asked_to_load_unconfirmed_code(self):
        self.machine.install_shared_engine()
        for name in ("A-omlx", "B-omlx"):
            self.machine.add_model(name)
        (self.machine.models / "engine.json").write_text('{"loaded": ["A-omlx"]}')
        plugin = self.machine.start()
        plugin.rescanned_models()
        self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "A-omlx"}))["state"], "succeeded")
        self.assertEqual(self.ask("B-omlx")[0], 200)
        own = self.machine.models / "B-omlx"
        (own / "own.py").write_text("pass\n")
        for text, reason in (('{"model_file": "own.py"}', "not_authorized"), ("{", "config_unreadable")):
            (own / "config.json").write_text(text)
            answer = self.ask("B-omlx")
            self.assertEqual(self.error(answer), (409, "conflict.capability_unavailable"))
            self.assertEqual(answer[2]["error"]["details"]["reason"], f"security.trust_remote_code_{reason}")
        self.assertEqual(self.ask("A-omlx")[0], 200)
        log = (self.machine.models / "requests.log").read_text().splitlines()
        self.assertEqual([json.loads(line)["model"] for line in log], ["B-omlx", "A-omlx"])

    def test_a_name_only_the_engine_itself_knows_is_refused(self):
        self.machine.install_shared_engine()
        self.machine.add_model("A-omlx")
        # Without weights it gets no configuration, but the engine lists every folder.
        (self.machine.models / "Unlisted").mkdir()
        (self.machine.models / "engine.json").write_text('{"loaded": ["A-omlx"]}')
        plugin = self.machine.start()
        plugin.rescanned_models()
        self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "A-omlx"}))["state"], "succeeded")
        listed = self.call("GET", "/v1/models", port=self.rows(plugin)["A-omlx"]["port"])[2]["data"]
        self.assertIn("Unlisted", [row["id"] for row in listed])
        for name in ("Unlisted", str(self.machine.models / "Unlisted")):
            self.assertEqual(self.error(self.ask(name)), (404, "provider.model_not_found"))
        self.assertEqual(self.error(self.ask("A-omlx", draft_model="Unlisted")), (400, "request.invalid_body"))
        self.assertFalse((self.machine.models / "requests.log").exists())
        self.assertEqual(self.ask("A-omlx")[0], 200)

    def test_a_command_line_names_a_model_only_when_it_does_so_exactly(self):
        target = Target("a", 1, "/m/A", "/m/A", "mlx_lm")
        for command in (
            "python /v/mlx_lm.server --model /m/A --port 1",
            "python3.12 -m mlx_lm.server --port 1 --model /m/A",
            "mlx_lm.server --model=/m/A",
            "mlx_lm.server --model /m/x/../A --port 1",
            "vllm serve /m/A --port 1",
        ):
            self.assertTrue(serves(command, target), command)
        for command in (
            "mlx_lm.server --model /m/A B --port 1",
            "mlx_lm.server --model /m/AB --port 1",
            "mlx_lm.server --model /m/B --port 1",
            "mlx_lm.server --model /m/A --model /m/B",
            "mlx_lm.server --model /m/A --mod /m/B --port 1",
            "mlx_lm.server --port 1",
            "tail -f /m/A",
        ):
            self.assertFalse(serves(command, target), command)
        spaced = self.machine.models / "user home" / "Alpha"
        spaced.mkdir(parents=True, exist_ok=True)
        link = self.machine.models / "link dir"
        link.symlink_to(self.machine.models / "user home")
        spaced_target = Target("Alpha", 1, str(spaced.resolve()), str(spaced.resolve()), "mlx_lm")
        self.assertTrue(serves(f"mlx_lm.server --model {link / 'Alpha'} --port 1", spaced_target))
        self.assertFalse(serves(f"mlx_lm.server --model {link / 'Alpha'} extra --port 1", spaced_target))


class Access(GatewayCase):
    def test_only_the_gateway_token_opens_it(self):
        plugin = self.started("Alpha")
        for token in (None, "", "wrong", CONTROL_TOKEN, FAKE[:-1], FAKE + "x"):
            for answer in (self.ask("Alpha", token=token), self.call("GET", "/health", token=token)):
                self.assertEqual(self.error(answer), (401, "auth.gateway_token_required"))
                error = answer[2]["error"]
                self.assertEqual(error["details"], {"token_source": "gateway"})
                self.assertEqual(error["message_key"], "errors.auth.gateway_token_required")
        self.assertEqual(self.error(self.ask("Alpha", token=None, headers={"Authorization": f"Basic {FAKE}"}))[0], 401)
        for headers in ({"Host": "evil.example"}, {"Origin": "http://evil.example"}, {"Host": f"localhost:{self.port}"}):
            for answer in (self.ask("Alpha", headers=headers), self.call("GET", "/v1/models", **headers)):
                self.assertEqual(self.error(answer), (403, "request.invalid_source"))
        self.assertEqual((self.requests("Alpha"), self.host.of("admit")), ([], []))

        health = self.call("GET", "/health")[2]
        self.assertTrue(GatewayCredential(self.token_file.parent).is_ours(health))
        self.assertEqual(health["model_count"], 1)
        shown = self.gateway(plugin)
        self.assertEqual([shown[key] for key in ("port", "running", "healthy", "compatible")], [self.port, True, True, True])
        self.assertEqual([(row["config"], row["bound"]) for row in shown["bindings"]["rows"]], [("Alpha", True)])
        endpoints = plugin.internal("local-models/endpoints")[1]
        self.assertEqual((endpoints["running"], endpoints["healthy"], endpoints["compatible"]), (True, True, True))

        self.assertEqual(plugin.post("/gateway/token/rotate")[0], 200)
        self.assertEqual(self.ask("Alpha")[0], 401)
        fresh = self.token_file.read_text()
        self.assertEqual(self.ask("Alpha", token=fresh)[0], 200)
        self.token_file.chmod(0o644)
        self.assertEqual(self.error(self.ask("Alpha", token=fresh)), (503, "provider.gateway.credentials_unavailable"))

    def test_no_token_is_left_anywhere(self):
        plugin = self.started("Alpha")
        answers = [self.ask("Alpha", stream=True), self.ask("none"), self.ask("Alpha", token="wrong-" + FAKE), self.call("GET", "/health")]
        answers += [self.call("GET", f"/{FAKE}?token={FAKE}"), self.call("GET", "/v1/models")]
        answers.append(plugin.post("/gateway/token/rotate"))
        fresh = self.token_file.read_text()
        answers += [self.ask("Alpha", token=fresh), self.gateway(plugin), plugin.get("/logs"), plugin.get("/operations")]
        answers += [plugin.internal(path) for path in ("health", "local-models/endpoints")]
        shown = self.gateway(plugin)
        answers += [plugin.finished(plugin.post("/gateway/restart", {"runtime_generation": shown["runtime_generation"]}))]
        pid = self.gateway(plugin)["pid"]
        process = subprocess.run(["/bin/ps", "eww", "-p", str(pid)], capture_output=True, text=True).stdout
        self.assertIn("gateway/main.py", process)
        self.assertTrue(wait_until(lambda: self.host.of("journal")))
        self.assertEqual(self.host.tokens, {f"Bearer {CONTROL_TOKEN}"})
        plugin.stop()
        heard = str([[str(part) for part in answer] if isinstance(answer, tuple) else answer for answer in answers])
        for token in (FAKE, fresh, CONTROL_TOKEN):
            for where in (heard, process, str(self.host.calls), json.dumps(self.seen("Alpha"))):
                self.assertNotIn(token, where)
            for path in self.machine.root.rglob("*"):
                if path.is_file() and path != self.token_file:
                    self.assertNotIn(token.encode(), path.read_bytes(), path.name)
        self.assertIn(("gateway", "plugin/gateway.log"), {(row["kind"], row["name"]) for row in answers[9][1]["files"]})


class Admission(GatewayCase):
    def test_without_the_hosts_consent_no_model_is_asked(self):
        plugin = self.started("Alpha")
        limited = {"error": {"code": "rate_limit.exceeded", "retryable": True, "details": {"retry_after_ms": 1500}}}
        cases = (
            (429, limited, (429, "rate_limit.exceeded")),
            (403, {"error": {"code": "resource.scope_denied"}}, (403, "resource.scope_denied")),
            (401, {"error": {"code": "auth.authentication_required"}}, (503, "storage.control_unavailable")),
            (*UNAVAILABLE, (503, "storage.control_unavailable")),
            (200, {"unexpected": True}, (503, "storage.control_unavailable")),
        )
        for status, document, expected in cases:
            self.host.refusals["admit"] = (status, document)
            answer = self.ask("Alpha")
            self.assertEqual(self.error(answer), expected)
        self.host.refusals["admit"] = (429, limited)
        self.assertEqual(self.ask("Alpha")[2]["error"]["details"], {"retry_after_ms": 1500})
        self.host.close()
        self.machine.host = None
        self.assertEqual(self.error(self.ask("Alpha")), (503, "storage.control_unavailable"))
        self.assertEqual(self.requests("Alpha"), [])
        self.assertTrue(process_alive(self.gateway(plugin)["pid"]))

    def test_a_numbered_request_runs_once_and_its_end_is_reported(self):
        plugin = self.started("Alpha")
        numbered = {"X-Client-Request-Id": "agent-1"}
        for disposition, code in (("replay_unavailable", "conflict.replay_unavailable"), ("idempotency", "conflict.idempotency")):
            self.host.refusals["inspect"] = (200, {"ok": True, "disposition": disposition})
            for model in ("Alpha", "gone"):
                self.assertEqual(self.error(self.ask(model, headers=numbered)), (409, code))
        self.host.refusals.clear()
        self.assertEqual(self.requests("Alpha"), [])
        status, headers, _text = self.ask("Alpha", headers=numbered, stream=True, reasoning_effort="low")
        self.assertEqual((status, headers["x-request-id"]), (200, "host-request"))
        sent = self.host.of("admit")[-1]
        self.assertEqual((sent["client_request_id"], sent["model"]), ("agent-1", str(self.machine.models / "Alpha")))
        self.assertRegex(sent["request_hash"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(self.requests("Alpha")[0]["chat_template_kwargs"], {"enable_thinking": True, "reasoning_effort": "low"})
        self.assertTrue(wait_until(lambda: len(self.host.of("settle")) == 1))
        self.assertEqual(self.host.of("settle"), [{"receipt": "receipt-1", "outcome": "completed"}])
        self.assertEqual(self.error(self.ask("Alpha", headers={"X-Client-Request-Id": "x" * 513})), (400, "request.invalid_header"))

        fleet = plugin.rescanned_models()["fleet_runtime_generation"]
        plugin.finished(plugin.post("/models/stop-all", {"runtime_generation": fleet}))
        self.assertFalse(self.gateway(plugin)["running"])
        (self.machine.models / "Alpha/behaviour.json").write_text('{"truncate": true}')
        plugin.finished(plugin.post("/gateway/start", {"runtime_generation": self.gateway(plugin)["runtime_generation"]}))
        plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertNotIn("[DONE]", self.ask("Alpha", stream=True)[2])
        self.assertTrue(wait_until(lambda: len(self.host.of("settle")) == 2))
        self.assertEqual(self.host.of("settle")[-1]["outcome"], "rejected")
        failed = [row for row in self.host.of("audit") if row.get("outcome") == "failed"]
        self.assertEqual([row["error_code"] for row in failed], ["provider.stream_truncated"])
        rows = [row for batch in self.host.of("journal") for row in batch["items"]]
        self.assertNotIn("hi", {value for row in rows for value in row.values()})
        self.assertEqual({row["surface"] for row in rows}, {"model-router"})

    def test_other_paths_and_broken_requests_are_refused(self):
        self.started("Alpha")
        body = {"model": "Alpha", "messages": []}
        cases = (
            (self.call("POST", "/v1/completions", body), (400, "request.unknown_selector")),
            (self.call("POST", "/v1/chat/completions/", body), (400, "request.unknown_selector")),
            (self.call("POST", "/health", body), (404, "request.route_not_registered")),
            (self.call("GET", "/v1/models/Alpha"), (404, "request.route_not_registered")),
            (self.call("POST", "/v1/chat/completions", b"{"), (400, "request.invalid_body")),
            (self.call("POST", "/v1/chat/completions", b"[]"), (400, "request.invalid_body")),
            (self.call("POST", "/v1/chat/completions", body, Content_Type="text/plain"), (415, "request.invalid_content_type")),
        )
        for answer, expected in cases:
            self.assertEqual(self.error(answer), expected)
        self.assertEqual(self.requests("Alpha"), [])


class Port(GatewayCase):
    def open_stream(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        self.addCleanup(connection.close)
        body = json.dumps({"model": "Alpha", "messages": [{"role": "user", "content": "hi"}], "stream": True})
        headers = {"Authorization": f"Bearer {FAKE}", "Content-Type": "application/json"}
        connection.request("POST", "/v1/chat/completions", body=body, headers=headers)
        reply = connection.getresponse()
        self.assertIn(b"he", reply.read1(4096))
        return connection, reply

    def test_an_update_moves_the_port_while_the_answer_goes_on(self):
        plugin = self.started("Alpha", hold=True)
        _connection, reply = self.open_stream()
        self.assertTrue(wait_until(lambda: plugin.internal("health")[1]["gateway_streams"] == 1))
        old = self.gateway(plugin)["pid"]
        # It must not wait: what is still running here only goes on once the test allows it.
        self.assertEqual(plugin.lifecycle("release", 2)[0], 200)
        self.assertFalse(listening(self.port))
        later = self.machine.start(version="0.1.1", active=False)
        self.assertEqual(later.activate("take_over", 3)[0], 200)
        state = self.gateway(later)
        self.assertEqual((state["port"], state["running"], state["occupied_by"]), (self.port, True, None))
        self.assertTrue(process_alive(old))
        self.assertEqual(plugin.internal("health")[1]["gateway_streams"], 1)
        (self.machine.models / "Alpha/go").touch()
        self.assertIn(b"[DONE]", reply.read())
        self.assertTrue(wait_until(lambda: not process_alive(old)))
        self.assertEqual(plugin.internal("health")[1]["gateway_streams"], 0)
        self.assertEqual(self.host.of("settle")[-1]["outcome"], "completed")
        self.assertEqual([row["role"] for row in self.recorded() if process_alive(row["pid"])], ["model", "gateway"])

    def test_a_reader_who_leaves_does_not_make_the_request_repeatable(self):
        self.started("Alpha", hold=True)
        connection, reply = self.open_stream()
        reply.close()
        connection.sock and connection.sock.close()
        connection.close()
        (self.machine.models / "Alpha/go").touch()
        self.assertTrue(wait_until(lambda: self.host.of("settle")))
        self.assertIn(self.host.of("settle")[-1]["outcome"], ("accepted", "completed"))

    def test_it_ends_with_the_plugin_however_that_ends(self):
        plugin = self.started("Alpha")
        pid = self.gateway(plugin)["pid"]
        plugin.process.send_signal(signal.SIGKILL)
        plugin.process.wait()
        self.assertTrue(wait_until(lambda: not process_alive(pid) and not listening(self.port)))
        again = self.machine.start()
        self.assertEqual(self.gateway(again)["port"], self.port)
        self.assertEqual(len([row for row in self.recorded() if row["role"] == "gateway"]), 1)

    def test_commands_start_and_stop_exactly_one(self):
        plugin = self.started("Alpha")
        first = self.gateway(plugin)
        stale = plugin.post("/gateway/stop", {"runtime_generation": "rg1_" + "0" * 16})
        self.assertEqual((stale[0], stale[1]["error"]["code"]), (409, "conflict.runtime_generation"))
        done = plugin.finished(plugin.post("/gateway/start", {"runtime_generation": first["runtime_generation"]}))
        self.assertEqual((done["result"]["note_code"], done["result"]["pid"]), ("already_running", first["pid"]))
        done = plugin.finished(plugin.post("/gateway/restart", {"runtime_generation": first["runtime_generation"]}))
        self.assertEqual((done["state"], done["result"]["port"], done["result"]["note_code"]), ("succeeded", self.port, None))
        self.assertNotEqual(done["result"]["pid"], first["pid"])
        self.assertFalse(process_alive(first["pid"]))
        done = plugin.finished(plugin.post("/gateway/stop", {"runtime_generation": done["result"]["runtime_generation"]}))
        self.assertEqual((done["result"]["running"], listening(self.port)), (False, False))
        self.assertEqual({row["reason_code"] for row in plugin.post("/gateway/rebind", key=None)[1]["bindings"]["rows"]}, {"router_stopped"})
        self.assertEqual([row["name"] for row in self.recorded()], ["Alpha"])
        self.assertTrue(process_alive(self.seen("Alpha")["pid"]))


class TakenPort(GatewayCase):
    """Something is already listening where the gateway should be."""

    def occupant(self, health: dict, *, recorded: bool, listens: bool = True) -> int:
        """Start a program on the port; one that does not listen has let go of it but still runs."""
        script = self.machine.root / "occupant.py"
        script.write_text(
            "import json, sys\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
            "class H(BaseHTTPRequestHandler):\n"
            "    def log_message(self, *a): pass\n"
            "    def do_GET(self):\n"
            "        open(sys.argv[0] + '.requests', 'a').write(str(self.headers))\n"
            "        raw = sys.argv[2].encode()\n"
            "        self.send_response(200); self.send_header('Content-Length', str(len(raw))); self.end_headers()\n"
            "        self.wfile.write(raw)\n"
            "if sys.argv[3] == 'idle': sys.stdin.read()\n"
            "else: HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n"
        )
        argv = [sys.executable, str(script), str(self.port), json.dumps(health), "listens" if listens else "idle"]
        process = subprocess.Popen(argv, start_new_session=True, stdin=subprocess.PIPE)
        self.addCleanup(process.stdin.close)
        self.machine.outsiders.append(process)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        if listens:
            self.assertTrue(wait_until(lambda: listening(self.port)))
        if recorded:
            env = {**os.environ, "TZ": "UTC0", "LC_ALL": "C"}
            text = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(process.pid)], capture_output=True, text=True, env=env).stdout
            from backend.host.processes import start_epoch

            tail = " ".join(argv[1:]).encode()
            row = {
                "name": "gateway-old",
                "role": "gateway",
                "port": self.port,
                "recorded_at": start_epoch(text),
                "argv_tail_sha256": hashlib.sha256(tail).hexdigest(),
                "argv_tail_length": len(tail),
                "pid": process.pid,
                "started_at": start_epoch(text),
            }
            self.ledger.write_text(json.dumps({"schema": "soiadeck.plugin-owned-processes/1", "processes": [row]}))
            self.ledger.chmod(0o600)
        return process.pid

    def ours(self) -> dict:
        return GatewayCredential(self.token_file.parent).fingerprints()

    def check_untouched(self) -> None:
        # A process that was ended would still answer to its number until it is collected.
        self.assertIsNone(self.machine.outsiders[-1].poll())

    def check_left_alone(self) -> None:
        plugin = self.machine.start()
        state = self.gateway(plugin)
        self.check_untouched()
        self.assertEqual((state["running"], state["wanted_port"], state["occupied_by"]["port"]), (True, self.port, self.port))
        self.assertGreater(state["port"], self.port)
        self.assertEqual(self.call("GET", "/health", port=state["port"])[0], 200)
        done = plugin.finished(plugin.post("/gateway/restart", {"runtime_generation": state["runtime_generation"]}))
        self.assertEqual((done["result"]["note_code"], done["result"]["note_args"]["wanted"]), ("gateway_port_changed", self.port))
        self.check_untouched()

    def test_our_own_gateway_left_behind_is_ended(self):
        pid = self.occupant(self.ours(), recorded=True)
        plugin = self.machine.start(active=False)
        self.assertTrue(wait_until(lambda: plugin.activate("take_over", 1)[0] == 200))
        state = self.gateway(plugin)
        self.assertEqual((state["port"], state["running"], state["occupied_by"]), (self.port, True, None))
        self.assertEqual(self.machine.outsiders[-1].wait(5), -signal.SIGTERM)
        self.assertNotIn(pid, [row["pid"] for row in self.recorded()])

    def test_one_that_answers_like_ours_but_is_not_recorded_stays(self):
        self.occupant(self.ours(), recorded=False)
        self.check_left_alone()

    def test_one_that_is_recorded_but_has_another_token_stays(self):
        self.occupant({**self.ours(), "instance": "0" * 24}, recorded=True)
        plugin = self.machine.start(active=False)
        self.assertTrue(wait_until(lambda: plugin.activate("take_over", 1)[0] == 200))
        self.check_untouched()
        self.assertEqual(self.gateway(plugin)["occupied_by"]["port"], self.port)

    def test_one_that_is_recorded_but_has_another_directory_stays(self):
        self.occupant({**self.ours(), "data_root_fingerprint": "0" * 24}, recorded=True)
        plugin = self.machine.start(active=False)
        self.assertTrue(wait_until(lambda: plugin.activate("take_over", 1)[0] == 200))
        self.check_untouched()

    def heard(self) -> str:
        log = self.machine.root / "occupant.py.requests"
        return log.read_text() if log.exists() else ""

    def test_another_program_on_a_recorded_port_never_gets_the_token(self):
        self.occupant(self.ours(), recorded=True, listens=False)
        self.occupant(self.ours(), recorded=False)
        plugin = self.machine.start(active=False)
        self.assertTrue(wait_until(lambda: plugin.activate("take_over", 1)[0] == 200))
        state = self.gateway(plugin)
        self.assertEqual((state["running"], state["occupied_by"]["port"]), (True, self.port))
        self.assertEqual(state["occupied_by"]["pids"], [self.machine.outsiders[-1].pid])
        self.assertEqual(self.heard(), "")
        self.assertEqual([process.poll() for process in self.machine.outsiders], [None, None])

    def test_without_a_port_listing_the_token_is_not_sent(self):
        self.occupant(self.ours(), recorded=True)
        self.machine.command("lsof", "exit 1")
        plugin = self.machine.start(active=False)
        self.assertTrue(wait_until(lambda: plugin.activate("take_over", 1)[0] == 200))
        self.assertEqual(self.gateway(plugin)["occupied_by"], {"port": self.port, "pids": []})
        self.assertEqual(self.heard(), "")
        self.check_untouched()

    def test_a_model_never_takes_the_gateways_place(self):
        plugin = self.ready("Alpha")
        pid = self.gateway(plugin)["pid"]
        self.edit_configuration("Alpha", port=self.port, cmd="")
        answer = plugin.post("/models/start", {"config": "Alpha", "acknowledged_models": ["Alpha"]})
        self.assertEqual(self.refused(answer, 409, "port_occupied")["pids"], [pid])
        self.assertTrue(process_alive(pid))
        self.assertEqual(self.gateway(plugin)["pid"], pid)


if __name__ == "__main__":
    unittest.main()
