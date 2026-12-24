"""What a shared oMLX process says about the models in its directory."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import FakeServer, Machine, free_port, wait_until  # noqa: E402

# Above the largest real pid, so no system tool can answer for a stand-in process.
OMLX_PID = 999001
MLX_PID = 999002
NAMES = ("A-omlx", "B-omlx", "C-omlx")


class OmlxState(unittest.TestCase):
    def setUp(self):
        self.machine = Machine()
        self.addCleanup(self.machine.close)
        self.folders = {name: self.machine.add_model(name) for name in NAMES}
        self.routes: dict[str, object] = {}
        self.server = FakeServer(self.routes)
        self.addCleanup(self.server.close)
        self.machine.context["models_base_port"] = self.server.port
        self.machine.command("ps", 'case "$*" in *rss=*) cat "$HERE/stats.txt";; *) cat "$HERE/ps.txt";; esac')
        (self.machine.commands / "stats.txt").write_text(
            "".join(f"{pid} 1.0 2097152 Wed Dec 23 10:00:00 2026\n" for pid in (OMLX_PID, MLX_PID))
        )
        self.machine.processes([(OMLX_PID, "omlx-server", self.server.port)])

    def listing(self) -> None:
        self.routes["/v1/models"] = {"object": "list", "data": [{"id": n, "owned_by": "omlx"} for n in NAMES]}

    def status(self, loaded=(), loading=()) -> None:
        self.listing()
        self.routes["/v1/models/status"] = {
            "model_count": len(NAMES),
            "loaded_count": len(loaded),
            "models": [
                {
                    "id": name,
                    "model_path": str(self.folders[name]),
                    "loaded": name in loaded,
                    "is_loading": name in loading,
                    "source_path": None,
                }
                for name in NAMES
            ],
        }

    def rows(self, document: dict) -> dict:
        return {row["name"]: row for row in document["models"]}

    def probed(self) -> dict:
        """Rescan, then wait until every model has a sampled runtime state."""
        self.plugin = self.machine.start()
        rows = self.rows(self.plugin.rescanned_models())

        def sampled() -> bool:
            rows.update(self.rows(self.plugin.get("/models")[1]))
            return all(row["state_updated_at"] is not None for row in rows.values())

        self.assertTrue(wait_until(sampled, 30))
        return rows

    def scan(self) -> dict:
        rows = self.probed()
        self.assertEqual({rows[name]["port"] for name in NAMES}, {self.server.port})
        return rows

    def states(self, rows: dict) -> dict:
        return {name: rows[name]["state"] for name in NAMES}

    def shared(self, rows: dict) -> dict:
        """(shared_process, idle model names) of every model in the directory."""
        return {
            name: (rows[name]["service"]["shared_process"], [m["name"] for m in rows[name]["service"]["idle_models"]])
            for name in NAMES
        }

    def test_stopping_the_only_loaded_model_names_the_idle_ones(self):
        self.status(loaded=("A-omlx",))
        rows = self.scan()
        self.assertEqual(
            self.shared(rows),
            {
                "A-omlx": (True, ["B-omlx", "C-omlx"]),
                "B-omlx": (True, ["C-omlx"]),
                "C-omlx": (True, ["B-omlx"]),
            },
        )
        self.assertEqual(
            rows["A-omlx"]["service"]["idle_models"][0],
            {"name": "B-omlx", "config": "B-omlx", "state": "stopped"},
        )
        self.assertEqual((rows["A-omlx"]["service"]["shared"], rows["B-omlx"]["service"]["shared"]), (False, True))

    def test_loaded_models_are_not_listed_as_idle(self):
        self.status(loaded=("A-omlx", "B-omlx"))
        self.assertEqual(
            self.shared(self.scan()),
            {"A-omlx": (True, ["C-omlx"]), "B-omlx": (True, ["C-omlx"]), "C-omlx": (True, [])},
        )

    def test_a_server_with_nothing_loaded_runs_no_model(self):
        self.status()
        rows = self.scan()
        self.assertEqual(self.states(rows), dict.fromkeys(NAMES, "stopped"))
        self.assertEqual(self.shared(rows)["A-omlx"], (True, ["B-omlx", "C-omlx"]))
        self.assertEqual([rows[n]["resident_bytes"] for n in NAMES], [None] * 3)
        self.assertEqual(self.plugin.internal("health")[1]["active_work"], [])

    def test_only_the_loaded_model_runs_and_carries_the_memory(self):
        self.status(loaded=("A-omlx",))
        rows = self.scan()
        self.assertEqual(self.states(rows), {"A-omlx": "running", "B-omlx": "stopped", "C-omlx": "stopped"})
        self.assertGreater(rows["A-omlx"]["resident_bytes"], 0)
        self.assertEqual([rows[n]["resident_bytes"] for n in ("B-omlx", "C-omlx")], [None, None])
        self.assertEqual([item["name"] for item in rows["B-omlx"]["service"]["other_models"]], ["A-omlx"])
        self.assertEqual(rows["A-omlx"]["service"]["other_models"], [])

    def test_a_model_being_loaded_is_loading(self):
        self.status(loading=("B-omlx",))
        self.assertEqual(
            self.states(self.scan()), {"A-omlx": "stopped", "B-omlx": "loading", "C-omlx": "stopped"}
        )

    def test_a_model_the_server_dropped_stops_on_a_later_read(self):
        self.status(loaded=("A-omlx",))
        self.scan()
        self.status()
        # Reads reuse one probe for a short while.
        self.assertTrue(wait_until(lambda: self.rows(self.plugin.get("/models")[1])["A-omlx"]["state"] == "stopped"))

    def test_a_bare_model_list_leaves_every_model_unclear(self):
        self.listing()
        rows = self.scan()
        self.assertEqual(self.states(rows), dict.fromkeys(NAMES, "unknown"))
        self.assertEqual([rows[n]["service"]["shared"] for n in NAMES], [None] * 3)
        self.assertEqual([rows[n]["resident_bytes"] for n in NAMES], [None] * 3)
        self.assertEqual([rows[n]["running"] for n in NAMES], [None] * 3)
        self.assertEqual(self.shared(rows), dict.fromkeys(NAMES, (None, [])))

    def test_a_status_that_stops_answering_does_not_stop_a_loaded_model(self):
        self.status(loaded=("A-omlx",))
        self.scan()
        del self.routes["/v1/models/status"]
        asked = self.server.seen.count("/v1/models/status")
        rows = {}

        def asked_again() -> bool:
            rows.update(self.rows(self.plugin.get("/models")[1]))
            return self.server.seen.count("/v1/models/status") > asked

        self.assertTrue(wait_until(asked_again))
        rows.update(self.rows(self.plugin.get("/models")[1]))
        self.assertEqual(self.states(rows), {"A-omlx": "running", "B-omlx": "unknown", "C-omlx": "unknown"})
        self.assertEqual(self.shared(rows)["A-omlx"], (True, ["B-omlx", "C-omlx"]))
        self.assertEqual(rows["A-omlx"]["service"]["idle_models"][0]["state"], "unknown")

    def test_another_engine_keeps_its_state_and_name(self):
        own = self.machine.add_model("Gamma")
        idle = self.machine.add_model("Delta")
        other = FakeServer({"/v1/models": {"data": [{"id": str(own)}]}})
        self.addCleanup(other.close)
        self.status()
        self.routes["/v1/models/status"]["models"] += [
            {"id": folder.name, "model_path": str(folder), "loaded": False, "is_loading": False}
            for folder in (own, idle)
        ]
        self.machine.processes(
            [
                (OMLX_PID, "omlx-server", self.server.port),
                (MLX_PID, f"mlx_lm.server --model {own} --port {other.port}", other.port),
            ]
        )
        rows = self.probed()
        self.assertEqual((rows["Gamma"]["state"], rows["Gamma"]["engine_current"]), ("running", "mlx_lm"))
        self.assertEqual((rows["Delta"]["state"], rows["Delta"]["engine"]), ("stopped", "mlx_lm"))
        for name in ("Gamma", "Delta"):
            service = rows[name]["service"]
            self.assertEqual((service["shared_process"], service["idle_models"]), (False, []))

    def test_a_foreign_server_on_a_shared_port_is_not_read_as_omlx(self):
        self.listing()
        self.machine.processes([(MLX_PID, "llama-server --port 1", self.server.port)])
        rows = self.probed()
        self.assertNotIn("omlx", [rows[n]["engine_current"] for n in NAMES])
        self.assertNotIn("/v1/models/status", self.server.seen)

    def test_a_bare_omlx_on_another_port_updates_cached_stopped_rows(self):
        registered_port = free_port()
        while registered_port == self.server.port:
            registered_port = free_port()
        self.machine.context["models_base_port"] = registered_port
        self.machine.processes([])
        self.plugin = self.machine.start()
        before = self.rows(self.plugin.rescanned_models())
        self.assertEqual(self.states(before), dict.fromkeys(NAMES, "stopped"))
        self.assertNotIn(self.server.port, {before[n]["port"] for n in NAMES})

        self.status(loaded=("A-omlx",), loading=("C-omlx",))
        self.machine.processes([(OMLX_PID, "omlx-server", self.server.port)])
        rows = {}

        def updated() -> bool:
            rows.update(self.rows(self.plugin.get("/models")[1]))
            return self.states(rows) == {"A-omlx": "running", "B-omlx": "stopped", "C-omlx": "loading"}

        self.assertTrue(wait_until(updated, 15), self.states(rows))
        self.assertEqual(rows["A-omlx"]["running"]["pid"], OMLX_PID)
        self.assertEqual(rows["A-omlx"]["running"]["port"], self.server.port)
        self.assertNotEqual(rows["A-omlx"]["port"], self.server.port)
        self.assertEqual(rows["C-omlx"]["running"]["pid"], OMLX_PID)
        self.assertEqual(rows["C-omlx"]["running"]["port"], self.server.port)
        self.assertIsNone(rows["B-omlx"]["running"])
        self.assertNotEqual(rows["B-omlx"]["port"], self.server.port)

        self.status()

        def all_stopped() -> bool:
            rows.update(self.rows(self.plugin.get("/models")[1]))
            return self.states(rows) == dict.fromkeys(NAMES, "stopped")

        self.assertTrue(wait_until(all_stopped, 15), self.states(rows))
        asked = self.server.seen.count("/v1/models/status")
        status_code, again = self.plugin.get("/models")
        self.assertEqual(status_code, 200)
        self.assertEqual(again["source"], "db")
        self.assertEqual(self.server.seen.count("/v1/models/status"), asked)


if __name__ == "__main__":
    unittest.main()
