"""Starting, stopping and talking to models, with real processes and a stand-in server."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import unittest
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import CONTROL_TOKEN, Machine, PREFIX, TOKEN, process_alive, wait_until  # noqa: E402


class Serving(unittest.TestCase):
    def setUp(self):
        self.machine = Machine()
        self.addCleanup(self.machine.close)
        self.machine.models = self.machine.root / "plain"
        self.machine.context["models_dirs"] = [str(self.machine.models)]
        self.machine.use_real_processes()
        self.machine.install_engine()
        self.ledger = self.machine.plugin / "data/owned-processes.json"

    def ready(self, *names: str, **behaviour):
        for name in names:
            folder = self.machine.add_model(name)
            (folder / "behaviour.json").write_text(json.dumps(behaviour))
        plugin = self.machine.start()
        plugin.rescanned_models()
        return plugin

    def rows(self, plugin) -> dict:
        return {row["name"]: row for row in plugin.rescanned_models()["models"]}

    def seen(self, name: str) -> dict:
        return json.loads((self.machine.models / name / "seen.json").read_text())

    def owned(self) -> list[dict]:
        return json.loads(self.ledger.read_text())["processes"]

    def edit_configuration(self, name: str, **changes) -> None:
        path = self.machine.plugin / "config/models.json"
        document = json.loads(path.read_text())
        next(row for row in document["configs"] if row["config"] == name).update(changes)
        path.write_text(json.dumps(document))

    def refused(self, answer: tuple[int, dict], status: int, reason: str) -> dict:
        self.assertEqual((answer[0], answer[1]["error"]["details"].get("reason")), (status, reason), answer)
        return answer[1]["error"]["details"]

    # start and stop

    def test_a_model_starts_once_per_key_and_stops(self):
        plugin = self.ready("Alpha")
        first = plugin.post("/models/start", {"config": "Alpha"}, key="one")
        done = plugin.finished(first)
        self.assertEqual((done["state"], done["kind"], done["subject"]), ("succeeded", "model_start", "Alpha"), done)
        self.assertEqual((done["result"]["returncode"], done["result"]["stopped_models"]), (0, []))
        again = plugin.post("/models/start", {"config": "Alpha"}, key="one")
        self.assertEqual(again, (202, {"operation_id": first[1]["operation_id"], "state": "succeeded", "replayed": True}))
        self.assertEqual(len(self.machine.model_processes()), 1)
        status, body = plugin.post("/models/start", {"config": "Beta"}, key="one")
        self.assertEqual((status, body["error"]["code"]), (409, "conflict.idempotency"))
        status, body = plugin.post("/models/start", {"config": "Alpha"}, key=None)
        self.assertEqual((status, body["error"]["code"]), (400, "request.invalid_header"))

        seen = self.seen("Alpha")
        self.assertEqual(seen["env"]["HOME"], str(self.machine.home))
        for hidden in (TOKEN, CONTROL_TOKEN, "PLUGIN_", "SOIADECK_"):
            self.assertNotIn(hidden, json.dumps(seen["env"]))
        self.assertEqual([(row["name"], row["pid"]) for row in self.owned()], [("Alpha", seen["pid"])])
        self.assertEqual(self.ledger.stat().st_mode & 0o777, 0o600)
        self.assertEqual(plugin.internal("health")[1]["active_work"], [{"kind": "model", "label": "Alpha"}])

        row = self.rows(plugin)["Alpha"]
        self.assertEqual((row["state"], row["running"]["pid"]), ("running", seen["pid"]))
        stale = plugin.post("/models/stop", {"config": "Alpha", "runtime_generation": "rg1_" + "0" * 16})
        self.assertEqual((stale[0], stale[1]["error"]["code"]), (409, "conflict.runtime_generation"))
        self.assertTrue(process_alive(seen["pid"]))
        stopped = plugin.finished(
            plugin.post("/models/stop", {"config": "Alpha", "runtime_generation": row["runtime_generation"]})
        )
        self.assertEqual((stopped["state"], stopped["result"]["not_stopped"]), ("succeeded", []), stopped)
        self.assertEqual((self.machine.model_processes(), self.owned()), ([], []))
        self.assertEqual(self.rows(plugin)["Alpha"]["state"], "stopped")

    def test_a_port_someone_else_uses_is_never_cleared(self):
        plugin = self.ready("Alpha")
        port = self.rows(plugin)["Alpha"]["port"]
        path = str(self.machine.models / "Alpha")
        stranger = self.machine.launch("--model", path, "--port", str(port))
        self.assertTrue(wait_until(lambda: self.rows(plugin)["Alpha"]["state"] == "running"))
        for body in ({"config": "Alpha"}, {"config": "Alpha", "acknowledged_models": ["Alpha"]}):
            details = self.refused(plugin.post("/models/start", body), 409, "port_occupied")
            self.assertEqual((details["port"], details["pids"]), (port, [stranger]))
        document = plugin.rescanned_models()
        self.assertEqual(document["unowned_models"], [{"name": "Alpha", "pid": stranger, "port": port}])
        generation = document["models"][0]["runtime_generation"]
        one = plugin.finished(plugin.post("/models/stop", {"config": "Alpha", "runtime_generation": generation}))
        every = plugin.finished(plugin.post("/models/stop-all", {"runtime_generation": document["fleet_runtime_generation"]}))
        for done in (one, every):
            self.assertEqual((done["state"], done["error"]["code"]), ("failed", "provider.model.not_owned"))
            left = {"name": "Alpha", "port": port, "pid": stranger, "reason": "not_owned"}
            self.assertEqual(done["result"]["not_stopped"], [left])
        self.assertTrue(process_alive(stranger))

    def test_what_cannot_start_is_refused_before_anything_happens(self):
        plugin = self.ready("Alpha")
        self.refused(plugin.post("/models/start", {"config": "none"}), 400, "unknown_config")
        for command in ("mlx_lm.server --model x; touch y", "mlx_lm.server | tee log", "mlx_lm.server --model $(id)"):
            self.edit_configuration("Alpha", cmd=command)
            self.refused(plugin.post("/models/start", {"config": "Alpha"}), 409, "provider.model.command_unsupported")
        self.edit_configuration("Alpha", cmd="")
        (self.machine.home / "mlx-env/bin/mlx_lm.server").unlink()
        details = self.refused(plugin.post("/models/start", {"config": "Alpha"}), 409, "provider.engine.not_installed")
        self.assertEqual(details["program"], "mlx_lm.server")
        self.assertFalse(self.ledger.exists())
        self.assertEqual(plugin.get("/operations")[1], {"operations": [], "count": 0})

    def test_a_model_that_dies_reports_its_last_words_without_secrets(self):
        plugin = self.ready("Alpha", exit=True)
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertEqual((done["state"], done["error"]["code"]), ("failed", "provider.model.start_failed"))
        self.assertIn("the weights cannot be read", done["result"]["output"])
        self.assertNotIn("sk-abcdef", json.dumps(done))
        self.assertEqual(self.owned(), [])

    def test_a_directory_with_spaces_needs_no_shell(self):
        self.machine.models = self.machine.home / "my models"
        self.machine.context["models_dirs"] = [str(self.machine.models)]
        plugin = self.ready("Alpha")
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertEqual(done["state"], "succeeded", done)
        self.assertEqual(self.seen("Alpha")["argv"][:2], ["--model", str(self.machine.models / "Alpha")])

    # changing versions

    def test_models_outlive_the_plugin_and_a_start_is_picked_up_by_the_next_one(self):
        plugin = self.ready("Alpha", delay=2)
        operation = plugin.post("/models/start", {"config": "Alpha"})[1]["operation_id"]
        self.assertTrue(wait_until(lambda: (self.machine.models / "Alpha/seen.json").exists()))
        busy = plugin.post("/models/start", {"config": "Alpha"})
        self.assertEqual((busy[0], busy[1]["error"]["code"]), (409, "conflict.operation_in_progress"))
        self.assertEqual(busy[1]["error"]["details"]["operation_id"], operation)
        self.assertEqual(plugin.lifecycle("release", 2)[0], 200)
        plugin.stop()
        pid = self.seen("Alpha")["pid"]
        self.assertTrue(process_alive(pid))
        later = self.machine.start(version="0.1.1", active=False)
        self.assertEqual(later.lifecycle("take_over", 3)[0], 200)
        done = later.settled(operation)
        self.assertEqual(done["state"], "succeeded", done)
        self.assertEqual(self.machine.model_processes(), [pid])
        generation = self.rows(later)["Alpha"]["runtime_generation"]
        later.finished(later.post("/models/stop", {"config": "Alpha", "runtime_generation": generation}))
        self.assertTrue(wait_until(lambda: not process_alive(pid)))

    def test_a_damaged_ledger_is_kept_and_rebuilt_from_what_can_be_proven(self):
        plugin = self.ready("Alpha", "Beta")
        for name in ("Alpha", "Beta"):
            self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": name}))["state"], "succeeded")
        plugin.stop()
        document = json.loads(self.ledger.read_text())
        beta = next(row for row in document["processes"] if row["name"] == "Beta")
        beta["started_at"] = "unreadable"
        damaged = json.dumps(document)
        self.ledger.write_text(damaged)

        plugin = self.machine.start()
        rows = self.rows(plugin)
        self.assertEqual([row["name"] for row in self.owned()], ["Alpha"])
        saved = list(self.ledger.parent.glob("owned-processes.json.damaged-*"))
        self.assertEqual([path.read_text() for path in saved], [damaged])
        self.assertEqual([row["name"] for row in plugin.get("/models")[1]["unowned_models"]], ["Beta"])
        fleet = plugin.get("/models")[1]["fleet_runtime_generation"]
        done = plugin.finished(plugin.post("/models/stop-all", {"runtime_generation": fleet}))
        self.assertEqual((done["error"]["code"], done["result"]["stopped_models"]), ("provider.model.not_owned", ["Alpha"]))
        self.assertFalse(process_alive(rows["Alpha"]["running"]["pid"]))
        self.assertTrue(process_alive(rows["Beta"]["running"]["pid"]))

    def test_a_ledger_that_breaks_while_running_blocks_starts_until_the_next_takeover(self):
        plugin = self.ready("Alpha")
        self.ledger.write_text("{")
        self.refused(plugin.post("/models/start", {"config": "Alpha"}), 409, "ledger_damaged")
        self.assertEqual(self.machine.model_processes(), [])
        self.assertEqual(plugin.lifecycle("release", 2)[0], 200)
        self.assertEqual(plugin.lifecycle("resume", 3)[0], 200)
        self.assertEqual(self.owned(), [])
        self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))["state"], "succeeded")

    # chat

    def stream(self, plugin, body: dict) -> str:
        call = urllib.request.Request(
            f"http://127.0.0.1:{plugin.port}{PREFIX}/chat",
            data=json.dumps(body).encode(),
            headers={"X-SoiaDeck-Proxy-Token": TOKEN},
        )
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(call, timeout=20) as reply:
            self.assertTrue(reply.headers["Content-Type"].startswith("text/event-stream"))
            return reply.read().decode()

    def test_chat_is_sent_once_and_only_to_the_model_the_page_saw(self):
        plugin = self.ready("Alpha")
        plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        row = self.rows(plugin)["Alpha"]
        body = {
            "model": "Alpha",
            "client_message_id": "cm_" + "1" * 32,
            "runtime_generation": row["runtime_generation"],
            "messages": [{"role": "user", "content": "hi"}],
        }
        text = self.stream(plugin, {**body, "stream": True})
        self.assertEqual(text.splitlines()[0], "data: " + json.dumps({"route": {"via": "direct", "port": row["port"]}}))
        self.assertTrue(text.rstrip().endswith("data: [DONE]"), text)
        status, repeat = plugin.post("/chat", {**body, "stream": True}, key=None)
        self.assertEqual((status, repeat["error"]["code"]), (409, "conflict.replay_unavailable"))
        changed = {**body, "messages": [{"role": "user", "content": "other"}], "stream": True}
        status, refused = plugin.post("/chat", changed, key=None)
        self.assertEqual((status, refused["error"]["code"]), (409, "conflict.idempotency"))

        status, plain = plugin.post("/chat", {**body, "client_message_id": "cm_" + "2" * 32}, key=None)
        self.assertEqual((status, plain["content"], plain["completion_tokens"]), (200, "hello", 9), plain)
        stale = {**body, "client_message_id": "cm_" + "3" * 32, "runtime_generation": "rg1_" + "0" * 16}
        status, refused = plugin.post("/chat", stale, key=None)
        self.assertEqual((status, refused["error"]["code"]), (409, "conflict.runtime_generation"))
        sent = (self.machine.models / "Alpha/requests.log").read_text().splitlines()
        self.assertEqual(len(sent), 2)

        (self.machine.models / "Alpha/behaviour.json").write_text('{"truncate": true}')
        fleet = plugin.get("/models")[1]["fleet_runtime_generation"]
        self.assertEqual(plugin.finished(plugin.post("/models/stop-all", {"runtime_generation": fleet}))["state"], "succeeded")
        plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        generation = self.rows(plugin)["Alpha"]["runtime_generation"]
        cut = {**body, "client_message_id": "cm_" + "4" * 32, "runtime_generation": generation, "stream": True}
        text = self.stream(plugin, cut)
        self.assertTrue(text.endswith('data: {"error": "provider.stream_truncated"}\n\n'), text)
        self.assertNotIn("[DONE]", text)
        capable = plugin.get("/chat/caps?model=Alpha")[1]
        self.assertEqual((capable["config"], capable["port"], capable["caps"]["template_found"]), ("Alpha", row["port"], False))
        self.assertEqual(plugin.get("/chat/caps?model=none")[0], 404)

    def test_a_speed_test_is_a_task_and_lands_in_the_history(self):
        plugin = self.ready("Alpha")
        plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        done = plugin.finished(plugin.post("/models/test", {"config": "Alpha"}))
        self.assertEqual((done["state"], done["result"]["config"]), ("succeeded", "Alpha"), done)
        self.assertEqual(plugin.get("/history/model?model=Alpha")[1]["test_stats"]["count"], 1)
        kinds = [row["kind"] for row in plugin.get("/operations?limit=5")[1]["operations"]]
        self.assertEqual(kinds, ["model_test", "model_start"])
        self.assertEqual(plugin.get("/operations?active=1")[1]["count"], 0)

    # logs

    def test_logs_are_redacted_and_nothing_outside_can_be_read(self):
        plugin = self.ready("Alpha")
        plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        outside = self.machine.root / "private.log"
        outside.write_text("private words\n")
        folder = Path(self.machine.context["model_logs_dir"])
        os.symlink(outside, folder / "Alpha/linked.log")
        os.symlink(self.machine.home, folder / "elsewhere")
        (self.machine.home / "other.log").write_text("private words\n")
        listed = plugin.get("/logs")[1]["files"]
        self.assertEqual([(row["name"], row["kind"]) for row in listed], [("model/Alpha/serve_Alpha.log", "model")])
        document = plugin.get("/logs/content?model=Alpha")[1]
        self.assertIn("loading", document["content"])
        self.assertNotIn("sk-abcdef", document["content"])
        for name in ("../private.log", str(outside), "model/../../private.log", "model/Alpha/linked.log", "model/elsewhere/other.log"):
            self.assertEqual(plugin.get(f"/logs/content?name={name}")[0], 404, name)
        with open(folder / "Alpha/serve_Alpha.log", "a") as log:
            log.write("2026-01-01 10:00:00 ERROR added later\n")
        more = plugin.get(f"/logs/content?model=Alpha&cursor={document['cursor'].replace('=', '%3D')}")[1]
        self.assertEqual(more["content"], "2026-01-01 10:00:00 ERROR added later")
        found = plugin.get("/logs/content?model=Alpha&level=WARNING")[1]["content"]
        self.assertEqual(found.splitlines(), ["2026-01-01 10:00:00 ERROR added later"])
        self.assertEqual(plugin.get("/logs/content?model=none")[1]["note"], "no_model_log")


if __name__ == "__main__":
    unittest.main()
