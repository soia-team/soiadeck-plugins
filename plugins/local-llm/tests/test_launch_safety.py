"""No model is left behind or stopped unasked."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.adapters.process_ledger import ROLE_MODEL, ProcessLedger  # noqa: E402
from backend.adapters.write_gate import WriteGate  # noqa: E402
from backend.host.runtime_lock import ModelChange, RuntimeLock, RuntimeLockTimeout  # noqa: E402
from backend.runtime_context import RuntimeContext, install  # noqa: E402
from backend.service.operations import OperationFailed, Task  # noqa: E402
from backend.service.serving_service import ServingService  # noqa: E402
from harness import ModelCase, free_port, process_alive, wait_until  # noqa: E402


class Restart(ModelCase):
    def test_a_changed_port_replaces_the_running_model(self):
        plugin = self.ready("Alpha")
        self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))["state"], "succeeded")
        old = self.seen("Alpha")["pid"]
        port = free_port()
        self.edit_configuration("Alpha", port=port, cmd="")
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertEqual(done["state"], "succeeded", done)
        new = self.seen("Alpha")["pid"]
        self.assertFalse(process_alive(old))
        self.assertEqual(self.machine.model_processes(), [new])
        self.assertEqual([(row["name"], row["pid"], row["port"]) for row in self.owned()], [("Alpha", new, port)])

    def test_moving_onto_another_models_port_asks_first(self):
        plugin = self.ready("Alpha", "Beta")
        for name in ("Alpha", "Beta"):
            self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": name}))["state"], "succeeded")
        before = sorted(self.machine.model_processes())
        self.edit_configuration("Alpha", port=self.rows(plugin)["Beta"]["port"], cmd="")
        details = self.refused(plugin.post("/models/start", {"config": "Alpha"}), 409, "shared_service")
        self.assertEqual([row["name"] for row in details["other_models"]], ["Beta"])
        self.assertEqual(sorted(self.machine.model_processes()), before)
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha", "acknowledged_models": ["Beta"]}))
        self.assertEqual((done["state"], done["result"]["stopped_models"]), ("succeeded", ["Beta"]), done)
        self.assertEqual(self.machine.model_processes(), [self.seen("Alpha")["pid"]])

    def test_nothing_starts_when_the_earlier_process_stays(self):
        earlier = mock.Mock(pid=5, port=1)
        earlier.name = "Alpha"
        ledger = mock.Mock()
        ledger.stop.return_value = False
        service = ServingService(
            ledger=ledger,
            catalog=mock.Mock(),
            generation=mock.Mock(),
            trust_guard=mock.Mock(),
            lock=mock.MagicMock(),
            stop_gateway=mock.Mock(),
        )
        checked = ({"config": "Alpha", "port": 2}, {}, ["x"], [earlier], [])
        with (
            mock.patch.object(service, "check_start", return_value=checked),
            mock.patch("backend.service.serving_service.model_launcher.start") as start,
            self.assertRaises(OperationFailed) as failed,
        ):
            service.start(Task("op", {"config": "Alpha", "acknowledged_models": []}))
        self.assertEqual(failed.exception.code, "provider.model.stop_failed")
        start.assert_not_called()


class Ledger(unittest.TestCase):
    def test_the_record_of_a_live_process_is_never_replaced(self):
        install(RuntimeContext({"PATH": os.environ["PATH"], "PLUGIN_DATA_DIR": tempfile.gettempdir()}))
        child = subprocess.Popen(["/bin/sleep", "60"], start_new_session=True)
        try:
            with tempfile.TemporaryDirectory() as folder:
                gate = WriteGate()
                gate.open()
                ledger = ProcessLedger(Path(folder) / "owned-processes.json", gate)
                owned = ledger.complete(ledger.begin("Alpha", ROLE_MODEL, 1, ["sleep", "60"]), child.pid)
                self.assertEqual(ledger.verified(), [owned])
                with self.assertRaises(Exception) as refused:
                    ledger.begin("Alpha", ROLE_MODEL, 2, ["sleep", "61"])
                self.assertEqual(type(refused.exception).__name__, "StillRunningError")
                self.assertEqual(ledger.read(), [owned])
                child.kill()
                child.wait()
                self.assertEqual(ledger.begin("Alpha", ROLE_MODEL, 2, ["sleep", "61"]).port, 2)
                self.assertEqual(len(ledger.read()), 1)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


class Lock(unittest.TestCase):
    def test_requests_share_it_and_a_change_waits_for_them(self):
        with tempfile.TemporaryDirectory() as folder:
            lock = RuntimeLock(Path(folder))
            change = lock.changing()
            with mock.patch.object(ModelChange, "_TIMEOUT_S", 0.1):
                with lock.sending(), lock.sending(), self.assertRaises(RuntimeLockTimeout), change:
                    self.fail("a model changed under a request")
                with change, change, self.assertRaises(RuntimeLockTimeout), lock.sending(timeout_s=0.1):
                    self.fail("a request was sent during a change")
                with lock.sending(timeout_s=0.1), lock.sending(timeout_s=0.1):
                    pass


class UntrustedLedger(ModelCase):
    def check_nothing_is_adopted(self, spoil) -> None:
        plugin = self.ready("Alpha")
        self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))["state"], "succeeded")
        pid = self.seen("Alpha")["pid"]
        plugin.stop()
        content = self.ledger.read_text()
        spoil()
        plugin = self.machine.start()
        self.assertEqual(self.owned(), [])
        self.assertFalse(self.ledger.is_symlink())
        self.assertEqual(self.ledger.stat().st_mode & 0o777, 0o600)
        saved = list(self.ledger.parent.glob("owned-processes.json.damaged-*"))
        self.assertEqual([path.read_text() for path in saved], [content])
        self.assertEqual([row["pid"] for row in plugin.rescanned_models()["unowned_models"]], [pid])
        self.assertTrue(process_alive(pid))

    def test_a_ledger_others_could_change_is_not_believed(self):
        self.check_nothing_is_adopted(lambda: self.ledger.chmod(0o666))

    def test_a_linked_ledger_is_not_believed(self):
        elsewhere = self.machine.root / "elsewhere.json"

        def link():
            self.ledger.rename(elsewhere)
            self.ledger.symlink_to(elsewhere)

        self.check_nothing_is_adopted(link)
        self.assertIn("Alpha", [row["name"] for row in json.loads(elsewhere.read_text())["processes"]])


class SharedEngine(ModelCase):
    """One process holds every model of the directory; it may not say which are loaded."""

    def setUp(self):
        super().setUp()
        self.program = self.machine.install_shared_engine()
        for name in ("A-omlx", "B-omlx"):
            self.machine.add_model(name)

    def state(self, **state) -> None:
        (self.machine.models / "engine.json").write_text(json.dumps(state))

    def begin(self, **state):
        self.state(**state)
        plugin = self.machine.start()
        plugin.rescanned_models()
        return plugin

    def started(self, **state):
        plugin = self.begin(**state)
        done = plugin.finished(plugin.post("/models/start", {"config": "A-omlx"}))
        self.assertEqual(done["state"], "succeeded", done)
        (pid,) = self.machine.model_processes()
        return plugin, pid

    def stop(self, plugin, name: str, **extra):
        generation = self.rows(plugin)[name]["runtime_generation"]
        return plugin.post("/models/stop", {"config": name, "runtime_generation": generation, **extra})

    def stop_all(self, plugin):
        fleet = plugin.rescanned_models()["fleet_runtime_generation"]
        return plugin.finished(plugin.post("/models/stop-all", {"runtime_generation": fleet}))

    def test_stopping_an_unloaded_model_asks_about_the_loaded_one(self):
        plugin, pid = self.started(loaded=["B-omlx"])
        rows = self.rows(plugin)
        self.assertEqual((rows["A-omlx"]["state"], rows["B-omlx"]["state"]), ("stopped", "running"))
        details = self.refused(self.stop(plugin, "A-omlx"), 409, "shared_service")
        self.assertEqual([row["name"] for row in details["other_models"]], ["B-omlx"])
        self.assertTrue(process_alive(pid))
        done = plugin.finished(self.stop(plugin, "A-omlx", acknowledged_models=["B-omlx"]))
        self.assertEqual((done["state"], done["result"]["stopped_models"]), ("succeeded", ["B-omlx"]), done)
        self.assertTrue(wait_until(lambda: not process_alive(pid)))

    def test_an_unclear_model_is_found_by_its_record_or_reported_as_not_stopped(self):
        plugin, pid = self.started()
        self.assertEqual({row["state"] for row in self.rows(plugin).values()}, {"unknown"})
        port = self.rows(plugin)["B-omlx"]["port"]
        done = plugin.finished(self.stop(plugin, "B-omlx"))
        self.assertEqual((done["state"], done["error"]["code"]), ("failed", "provider.model.state_unclear"), done)
        self.assertEqual(
            done["result"]["not_stopped"], [{"name": "B-omlx", "port": port, "pid": None, "reason": "unclear"}]
        )
        self.assertTrue(process_alive(pid))
        done = plugin.finished(self.stop(plugin, "A-omlx"))
        self.assertEqual((done["state"], done["result"]["not_stopped"]), ("succeeded", []), done)
        self.assertTrue(wait_until(lambda: not process_alive(pid)))

    def test_stopping_everything_ends_our_own_silent_process(self):
        plugin, pid = self.started()
        done = self.stop_all(plugin)
        self.assertEqual((done["state"], done["result"]["not_stopped"]), ("succeeded", []), done)
        self.assertTrue(wait_until(lambda: not process_alive(pid)))

    def test_a_strangers_silent_process_is_reported_and_left_alone(self):
        self.state()
        port = free_port()
        self.machine.context["models_base_port"] = port
        pid = self.machine.launch("serve", "--model-dir", str(self.machine.models), "--port", str(port), program=self.program)
        plugin = self.begin()
        self.assertTrue(wait_until(lambda: {row["state"] for row in self.rows(plugin).values()} == {"unknown"}))
        self.assertEqual(self.rows(plugin)["A-omlx"]["port"], port)
        one, every = plugin.finished(self.stop(plugin, "A-omlx")), self.stop_all(plugin)
        for done, names in ((one, ["A-omlx"]), (every, ["A-omlx", "B-omlx"])):
            self.assertEqual((done["state"], done["error"]["code"]), ("failed", "provider.model.state_unclear"), done)
            left = done["result"]["not_stopped"]
            self.assertEqual([(row["name"], row["reason"]) for row in left], [(name, "unclear") for name in names])
        self.assertTrue(process_alive(pid))


if __name__ == "__main__":
    unittest.main()
