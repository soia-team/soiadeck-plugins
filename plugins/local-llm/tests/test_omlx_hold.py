"""How long an answer from a shared oMLX process stays good once it stops answering."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.service import omlx_runtime_probe as probe  # noqa: E402

PORT = 40001
ASSETS = {name: {"name": name, "path": f"/models/{name}", "port": PORT} for name in ("A", "B")}
SILENT = (None, None)  # what the HTTP adapter returns after a timeout


class Machine:
    def __init__(self):
        self.pid, self.started, self.answer = 41, 1000, SILENT

    def probe_json(self, _url, *, timeout):
        return self.answer

    def port_pids(self, _port, _snap):
        return [self.pid]

    def port_listening(self, _port, _snap):
        return True

    def proc_stats(self, pids):
        return {pid: {"started_at": self.started} for pid in pids}

    def loaded(self, name):
        entry = {"id": name, "model_path": f"/models/{name}", "loaded": True, "is_loading": False}
        self.answer = (200, {"models": [entry]})


class DetailedMachine(Machine):
    def __init__(self):
        super().__init__()
        self.detail: tuple[int | None, dict | None, str | None] = (None, None, "timeout")

    def probe_json_detail(self, _url, *, timeout):
        return self.detail

    def loaded_detail(self, name):
        entry = {"id": name, "model_path": f"/models/{name}", "loaded": True, "is_loading": False}
        self.detail = (200, {"models": [entry]}, None)


class Hold(unittest.TestCase):
    def setUp(self):
        probe._confirmed.clear()
        self.now = 0.0
        for patcher in (
            mock.patch.object(probe.time, "monotonic", lambda: self.now),
            mock.patch.object(probe, "expand_user", str),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.machine = Machine()

    def states(self) -> dict:
        proc = {"pid": self.machine.pid, "engine": "omlx", "port": str(PORT)}
        matches, _ports = probe.collect_omlx_state(
            assets=ASSETS,
            procs=[proc],
            snap={"listen": {str(PORT): [self.machine.pid]}},
            by_pid={self.machine.pid: proc},
            port_snapshot=self.machine,
            http=self.machine,
        )
        return {name: matches.get(f"/models/{name}", (None, "stopped"))[1] for name in ASSETS}

    def test_a_silent_server_that_never_answered_is_unclear(self):
        self.assertEqual(self.states(), {"A": "unknown", "B": "unknown"})

    def test_a_timeout_reports_checking_not_unknown(self):
        self.machine = DetailedMachine()
        self.assertEqual(self.states(), {"A": "checking", "B": "checking"})

    def test_an_unsupported_404_still_reports_unknown(self):
        self.machine = DetailedMachine()
        self.machine.detail = (404, None, None)
        self.assertEqual(self.states(), {"A": "unknown", "B": "unknown"})

    def test_a_timeout_holds_confirmed_model_and_marks_others_checking(self):
        self.machine = DetailedMachine()
        self.machine.loaded_detail("A")
        self.states()
        self.machine.detail = (None, None, "timeout")
        self.now = probe.HOLD_S
        self.assertEqual(self.states(), {"A": "running", "B": "checking"})
        self.now = probe.HOLD_S + 1
        self.assertEqual(self.states(), {"A": "checking", "B": "checking"})

    def test_a_confirmed_model_is_held_for_a_while_then_unclear(self):
        self.machine.loaded("A")
        self.states()
        self.machine.answer = SILENT
        self.now = probe.HOLD_S
        self.assertEqual(self.states(), {"A": "running", "B": "unknown"})
        self.now = probe.HOLD_S + 1
        self.assertEqual(self.states(), {"A": "unknown", "B": "unknown"})

    def test_a_restarted_process_inherits_nothing(self):
        for change in ({"pid": 42}, {"started": 2000}, {"started": None}):
            with self.subTest(change):
                self.machine = Machine()
                self.machine.loaded("A")
                self.states()
                self.machine.answer = SILENT
                vars(self.machine).update(change)
                self.assertEqual(self.states()["A"], "unknown")


if __name__ == "__main__":
    unittest.main()
