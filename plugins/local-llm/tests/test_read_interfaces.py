"""Catalog, engines, history and market answers of the running plugin."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.service.port_sharing import describe_ports  # noqa: E402
from harness import FakeServer, Machine, PREFIX, request  # noqa: E402

MANIFEST = json.loads((Path(__file__).resolve().parent.parent / "soiadeck-plugin.json").read_text())


class ReadInterfaces(unittest.TestCase):
    def setUp(self):
        self.machine = Machine()
        self.addCleanup(self.machine.close)

    def test_only_the_host_gets_in_and_every_declared_route_exists(self):
        plugin = self.machine.start()
        for token in (None, "wrong", ""):
            status, body = request(plugin.port, "GET", f"{PREFIX}/models", token=token)
            self.assertEqual((status, body["error"]["code"]), (403, "permission.capability_denied"))
        status, body = plugin.get("/not-there")
        self.assertEqual((status, body["error"]["details"]["resource"]), (404, "route"))
        self.assertEqual(plugin.get("/models/../models")[0], 404)
        for interface in MANIFEST["interfaces"]:
            if interface["path"].endswith(("/market/search", "/market/model")):
                continue
            path = interface["path"].replace("{operation_id}", "op_" + "0" * 32)
            status, body = request(plugin.port, interface["method"], path, {} if interface["method"] == "POST" else None)
            self.assertNotEqual((body.get("error") or {}).get("details", {}).get("resource"), "route", path)
            self.assertIn(status, (404,) if "{" in interface["path"] else (200, 400, 503), path)

    def test_models_come_from_the_users_directory_not_the_plugins_own_home(self):
        self.machine.add_model("Alpha 7B")
        self.machine.add_model("org/Nested-13B")
        plugin = self.machine.start()
        document = plugin.rescanned_models()
        self.assertEqual({row["name"] for row in document["models"]}, {"Alpha 7B", "org/Nested-13B"})
        self.assertEqual(document["models"][0]["path_display"][:2], "~/")
        config = json.loads((self.machine.plugin / "config/models.json").read_text())
        ports = {row["config"]: row["port"] for row in config["configs"]}
        self.assertEqual(set(ports), {"Alpha 7B", "org__Nested-13B"})
        self.assertTrue(all(self.machine.base_port <= port < self.machine.base_port + 10 for port in ports.values()))

        status, detail = plugin.get("/models/detail?name=Alpha%207B")
        self.assertEqual((status, detail["name"], detail["live"]), (200, "Alpha 7B", None))
        self.assertEqual(detail["trust_remote_code_audit"], {"available": False, "count": 0, "last_event": None})
        status, body = plugin.get("/models/detail?name=missing")
        self.assertEqual((status, body["error"]["details"]["resource"]), (404, "model"))

    def test_one_broken_model_or_folder_leaves_the_others_listed(self):
        for name in ("Alpha", "org/Beta"):
            self.machine.add_model(name)
        plugin = self.machine.start()
        self.assertEqual(len(plugin.rescanned_models()["models"]), 2)
        broken = {
            "List": [],
            "Text": "text",
            "Quantization": {"quantization": "4bit", "num_hidden_layers": 40},
            "Layers": {"num_hidden_layers": "40"},
            "Nested": {"text_config": [1], "architectures": [7], "model_type": ["a"], "max_position_embeddings": "x"},
            "Inner": {"text_config": {"num_hidden_layers": [3], "dtype": 1}, "quantization": {"bits": "four"}},
        }
        for name, document in broken.items():
            (self.machine.add_model(name) / "config.json").write_text(json.dumps(document))
        template = self.machine.add_model("Template") / "chat_template.jinja"
        template.write_text("enable_thinking")
        locked = self.machine.add_model("locked/Inner").parent
        for path in (template, locked):
            path.chmod(0)
            self.addCleanup(path.chmod, 0o755)
        document = plugin.rescanned_models()
        expected = {"Alpha", "org/Beta", "Template", *broken}
        self.assertEqual({row["name"] for row in document["models"]}, expected, plugin.log.read_text())
        self.assertTrue(all(row["port"] for row in document["models"]), document["models"])
        for name in expected:
            self.assertEqual(plugin.get(f"/models/detail?name={name.replace('/', '%2F')}")[0], 200, name)
        probe = plugin.internal("local-models/dir-probe", {"dirs": [str(self.machine.models)]})
        self.assertEqual(probe[1]["probes"][0]["count"], len(expected), probe)

    def test_a_pushed_context_changes_the_directories(self):
        plugin = self.machine.start()
        other = self.machine.home / "elsewhere"
        folder = other / "Beta"
        folder.mkdir(parents=True)
        (folder / "model.safetensors").write_bytes(b"\0")
        pushed = {**self.machine.context, "models_dirs": [str(other)]}
        self.assertEqual(plugin.internal("config", {"local_models_context": pushed})[0], 200)
        self.assertEqual([row["name"] for row in plugin.rescanned_models()["models"]], ["Beta"])
        self.assertEqual(plugin.internal("config", {"local_models_context": {"user_home": 1}})[0], 200)
        self.assertEqual([row["name"] for row in plugin.rescanned_models()["models"]], ["Beta"])

    def test_without_a_base_port_no_port_is_made_up(self):
        self.machine.add_model("Alpha")
        del self.machine.context["models_base_port"]
        plugin = self.machine.start()
        document = plugin.rescanned_models()
        self.assertEqual([(row["name"], row["port"]) for row in document["models"]], [("Alpha", None)])
        self.assertFalse((self.machine.plugin / "config/models.json").exists())

    def test_ports_the_host_reserves_are_neither_assigned_nor_asked(self):
        reserved = FakeServer({"/v1/models": {"data": [{"id": "Alpha"}]}})
        self.addCleanup(reserved.close)
        self.machine.context["models_base_port"] = reserved.port
        self.machine.add_model("Alpha")
        plugin = self.machine.start(PLUGIN_PROTECTED_PORTS=f"{reserved.port},{reserved.port + 1}")
        port = plugin.rescanned_models()["models"][0]["port"]
        self.assertGreater(port, reserved.port + 1)
        self.assertEqual(reserved.seen, [])
        plugin.stop()
        (self.machine.plugin / "config/models.json").unlink()
        plugin = self.machine.start()
        self.assertEqual(plugin.rescanned_models()["models"][0]["port"], reserved.port)
        self.assertTrue(reserved.seen)

    def test_a_running_model_is_shown_with_its_port_usage_and_identity(self):
        self.machine.models = self.machine.root / "plain"
        self.machine.context["models_dirs"] = [str(self.machine.models)]
        path = self.machine.add_model("Alpha")
        self.machine.add_model("Beta")
        server = FakeServer({"/v1/models": {"data": [{"id": str(path)}]}})
        self.addCleanup(server.close)
        self.machine.processes([(4242, f"python /venv/bin/mlx_lm.server --model {path} --port {server.port}", server.port)])
        self.machine.command(
            "ps", 'case "$*" in *lstart*) echo "4242 12.5 2048 Wed Dec 23 10:00:00 2026";; *) cat "$HERE/ps.txt";; esac'
        )
        plugin = self.machine.start()
        rows = {row["name"]: row for row in plugin.rescanned_models()["models"]}
        self.assertEqual((rows["Alpha"]["state"], rows["Beta"]["state"]), ("running", "stopped"))
        self.assertEqual((rows["Alpha"]["running"]["pid"], rows["Alpha"]["runtime"]["rss_mb"]), (4242, 2.0))
        self.assertRegex(rows["Alpha"]["runtime_generation"], r"^rg1_[0-9a-f]{16}$")
        self.assertEqual(
            rows["Alpha"]["service"],
            {
                "port": server.port,
                "shared": False,
                "other_models": [],
                "unknown_process": False,
                "shared_process": False,
                "idle_models": [],
            },
        )
        with sqlite3.connect(self.machine.database) as db:
            sessions = db.execute("SELECT model, pid, started_at FROM t_llm_sessions").fetchall()
        db.close()
        self.assertEqual(sessions, [("Alpha", 4242, 1798020000)])

        endpoints = plugin.internal("local-models/endpoints")[1]
        self.assertEqual((endpoints["running"], endpoints["gateway_models"]), (True, ["Alpha", "Beta"]))
        self.assertNotIn("gateway_token", endpoints)
        listed = plugin.internal("local-models/configs")[1]["services"]
        self.assertEqual([(item["name"], item["engine"]) for item in listed], [("Alpha", "mlx_lm"), ("Beta", "mlx_lm")])

    def test_history_is_read_from_the_existing_tables(self):
        plugin = self.machine.start()
        now = int(time.time())
        with sqlite3.connect(self.machine.database) as db:
            db.execute(
                "INSERT INTO t_llm_sessions(model, started_at, ended_at, peak_rss_mb) VALUES ('A', ?, ?, 10)",
                (now - 600, now - 60),
            )
            db.executemany(
                "INSERT INTO t_llm_samples VALUES (?, 'A', 7, ?, 50)", [(now - 300, 100.0), (now - 200, 300.0)]
            )
            db.executemany(
                "INSERT INTO t_llm_tests(tested_at, model, is_ok, latency_ms, tok_s) VALUES (?, 'A', ?, 100, ?)",
                [(now - 100, 1, 42.0), (now - 50, 0, None)],
            )
        db.close()
        status, history = plugin.get("/history/model?model=A&hours=1")
        self.assertEqual(status, 200)
        self.assertEqual(history["window_runtime_s"], 540)
        self.assertEqual(max(point["rss_peak"] for point in history["points"]), 300.0)
        self.assertEqual((history["test_stats"]["count"], history["test_stats"]["ok"]), (2, 1))
        events = {event["kind"]: event for event in history["events"]}
        self.assertEqual(set(events), {"stop", "fail"})
        self.assertEqual((events["stop"]["note_code"], events["stop"]["note_args"]), ("event.ran_for", {"seconds": 540}))
        self.assertNotIn("gpu_series", history)
        self.assertNotIn("gpu_avg", history["points"][0])
        series = plugin.get("/history/models?names=A,B")[1]["series"]
        self.assertEqual([point["tok_s"] for point in series["A"]], [42.0])
        summary = plugin.internal("local-models/summary")[1]
        self.assertEqual(summary["history_rows"]["t_llm_tests"], 2)
        self.assertEqual(summary["usage"]["models"][0]["seconds"], 540)
        later = plugin.internal(f"local-models/summary?start_ms={(now - 80) * 1000}")[1]
        self.assertEqual(later["history_rows"]["t_llm_tests"], 1)

    def test_queries_are_strict(self):
        plugin = self.machine.start()
        for path, field in (
            ("/models?refresh=yes", "refresh"),
            ("/models?refresh=1&refresh=1", "refresh"),
            ("/models/detail", "name"),
            ("/history/model?model=A&hours=0", "hours"),
            ("/history/model?model=A&hours=nan", "hours"),
            (f"/history/models?names={','.join(['a'] * 101)}", "names"),
            ("/engines/plan?name=ollama&action=remove", "action"),
            ("/engines/plan?name=nothing", "name"),
            ("/models/trust-remote-code/audit?limit=101", "limit"),
        ):
            status, body = plugin.get(path)
            self.assertEqual(
                (status, body["error"]["code"], body["error"]["details"]["field"]),
                (400, "request.invalid_query", field),
                path,
            )
            self.assertEqual(body["error"]["request_id"], "req-1")

    def test_engines_are_found_in_the_users_environment(self):
        binary = self.machine.home / "mlx-env/bin/mlx_lm.server"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\n")
        binary.chmod(0o755)
        plugin = self.machine.start()
        document = plugin.get("/engines")[1]
        rows = {row["name"]: row for row in document["engines"]}
        self.assertEqual(document["venv"]["path"], str(self.machine.home / "mlx-env"))
        if document["is_apple_silicon"]:
            self.assertTrue(rows["mlx_lm"]["installed"])
            status, body = plugin.get("/engines/plan?name=mlx_lm&action=install")
            self.assertEqual((status, body["error"]["code"]), (409, "conflict.capability_unavailable"))
            self.assertEqual(body["error"]["details"]["reason"], "provider.engine.already_installed")

    def test_market_search_uses_the_configured_mirror_and_is_cached(self):
        repo = {"id": "org/Tiny-4bit", "modelId": "org/Tiny-4bit", "downloads": 5, "likes": 1, "tags": ["mlx"]}
        mirror = FakeServer({"/api/models": [repo]})
        self.addCleanup(mirror.close)
        self.machine.context["env"] = {"SOIADECK_LLM_HF_BASE": mirror.url, "SOIADECK_LLM_MODELSCOPE_BASE": mirror.url}
        plugin = self.machine.start()
        status, document = plugin.get("/market/search?q=tiny&source=hf&fmt=all")
        self.assertEqual((status, document["sources"][0]["ok"]), (200, True), document)
        self.assertEqual([row["id"] for row in document["models"]], ["org/Tiny-4bit"])
        self.assertTrue(mirror.seen)
        with sqlite3.connect(self.machine.database) as db:
            self.assertEqual(db.execute("SELECT repo_id FROM t_llm_market_models").fetchall(), [("org/Tiny-4bit",)])
        db.close()
        self.assertEqual(document["sources"][0]["note_code"], "hf_no_total")
        broken = plugin.get("/market/search?q=other&source=ms&fmt=all")[1]["sources"][0]
        self.assertEqual(
            (broken["ok"], broken["error_code"], broken["error_args"]),
            (False, "provider.market.source_http_error", {"status": 404}),
        )
        invalid = plugin.get("/market/model?id=none")[1]
        self.assertEqual(invalid["error_code"], "provider.market.invalid_repository_id")
        self.assertEqual(plugin.get("/market/tasks")[1], {"tasks": []})
        self.assertTrue(plugin.get("/market/tasks-list")[1]["tasks"])

    def test_an_oversized_market_answer_is_refused_instead_of_held(self):
        filler = "x" * (9 << 20)
        mirror = FakeServer({"/api/models": [{"id": "org/Tiny", "tags": [filler]}]})
        self.addCleanup(mirror.close)
        self.machine.context["env"] = {"SOIADECK_LLM_HF_BASE": mirror.url}
        plugin = self.machine.start()
        source = plugin.get("/market/search?q=tiny&source=hf&fmt=all")[1]["sources"][0]
        self.assertEqual(
            (source["ok"], source["error_code"], source["error_args"]),
            (False, "provider.market.source_answer_too_large", {"megabytes": 8}),
        )

    def test_directory_probe_reports_each_directory_and_creates_none(self):
        self.machine.add_model("Alpha")
        missing = self.machine.home / "missing"
        plugin = self.machine.start(active=False)
        status, body = plugin.internal("local-models/dir-probe", {"dirs": ["~/models", str(missing)]})
        self.assertEqual(status, 200)
        self.assertEqual([(row["exists"], row["count"]) for row in body["probes"]], [(True, 1), (False, 0)])
        self.assertEqual(body["probes"][0]["size_gb"], body["probes"][0]["models"][0]["size_gb"])
        self.assertFalse(missing.exists())
        self.assertEqual(plugin.internal("local-models/dir-probe", {"dirs": "x"})[0], 400)


class PortSharing(unittest.TestCase):
    @staticmethod
    def row(name, *, port=None, pid=None, state="stopped", config_port=8000):
        running = {"pid": pid, "port": port, "role": "main"} if pid else None
        return {"name": name, "config": name, "state": state, "running": running, "port": config_port}

    def describe(self, rows, listen, processes=(), error=None):
        snap = {"listen": listen, "error": error}
        return describe_ports(rows, snap, list(processes))

    def test_blocks(self):
        a = self.row("a", port=8000, pid=5, state="running")
        b = self.row("b", port=8000, pid=5, state="running")
        c = self.row("c")
        shared = self.describe([a, b, c], {"8000": [5]}, [{"pid": 5, "engine": "omlx"}])
        self.assertEqual([item["name"] for item in shared["a"]["other_models"]], ["b"])
        self.assertEqual([item["name"] for item in shared["c"]["other_models"]], ["a", "b"])
        self.assertTrue(shared["c"]["shared"])

        alone = self.describe([a, c], {"8000": [5]})
        self.assertEqual((alone["a"]["shared"], alone["a"]["unknown_process"]), (False, False))
        stranger = self.describe([c], {"8000": [9]})
        self.assertEqual((stranger["c"]["shared"], stranger["c"]["unknown_process"]), (False, True))
        silent = self.describe([c], {"8000": [9]}, [{"pid": 9, "engine": "omlx"}])
        self.assertEqual((silent["c"]["shared"], silent["c"]["unknown_process"]), (None, False))
        blind = self.describe([c], {}, error="lsof failed")
        self.assertIsNone(blind["c"]["shared"])
        self.assertEqual((blind["c"]["shared_process"], blind["c"]["idle_models"]), (None, []))


if __name__ == "__main__":
    unittest.main()
