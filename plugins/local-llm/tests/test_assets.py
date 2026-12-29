"""Downloads, deletions, engines and trust: what may change on disk, and what never may."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.adapters import safe_paths  # noqa: E402
from backend.service import chat_service  # noqa: E402
from harness import CONTROL_TOKEN, FakeServer, Machine, wait_until  # noqa: E402

WEIGHTS = bytes(range(256)) * 8192


class Assets(unittest.TestCase):
    def setUp(self):
        self.machine = Machine()
        self.addCleanup(self.machine.close)
        self.machine.use_real_processes()
        self.go_on = threading.Event()
        self.addCleanup(self.go_on.set)
        self.ranges: list[str | None] = []

    def mirror(self, *extra: str, slow: bool = False) -> None:
        files = {"config.json": b'{"model_type": "qwen3"}', "model.safetensors": WEIGHTS}
        siblings = [{"rfilename": name, "size": len(data)} for name, data in files.items()]
        siblings += [{"rfilename": name, "size": 5} for name in extra]

        def weights(handler, _body):
            wanted = handler.headers.get("Range")
            self.ranges.append(wanted)
            start = int(wanted[6:-1]) if wanted else 0
            handler.send_response(206 if wanted else 200)
            handler.send_header("Content-Length", str(len(WEIGHTS) - start))
            handler.end_headers()
            half = len(WEIGHTS) // 2
            try:
                handler.wfile.write(WEIGHTS[start:half] if start < half else b"")
                handler.wfile.flush()
                if slow and not wanted:
                    self.go_on.wait(20)
                handler.wfile.write(WEIGHTS[max(start, half) :])
            except OSError:
                pass

        def config(handler, _body):
            handler.send_response(200)
            handler.end_headers()
            handler.wfile.write(files["config.json"])

        server = FakeServer(
            {
                "/api/models/org/Tiny": {"id": "org/Tiny", "siblings": siblings, "tags": ["mlx"]},
                "/org/Tiny/resolve/main/config.json": config,
                "/org/Tiny/resolve/main/model.safetensors": weights,
            }
        )
        self.addCleanup(server.close)
        self.server = server
        self.machine.context["env"] = {"SOIADECK_LLM_HF_BASE": server.url, "SOIADECK_LLM_MODELSCOPE_BASE": server.url}

    def request(self) -> dict:
        return {"id": "org/Tiny", "source": "hf", "dir": str(self.machine.models)}

    def partial(self) -> Path:
        return self.machine.models / ".soiadeck-download/org__Tiny/model.safetensors"

    # downloads

    def test_a_download_appears_only_when_complete(self):
        self.mirror("../../escape.txt", "/absolute.txt")
        plugin = self.machine.start()
        done = plugin.finished(plugin.post("/market/install", self.request()))
        self.assertEqual((done["state"], done["result"]["state"]), ("succeeded", "done"), done)
        target = self.machine.models / "Tiny"
        self.assertEqual({path.name for path in target.iterdir()}, {"config.json", "model.safetensors"})
        self.assertEqual((target / "model.safetensors").read_bytes(), WEIGHTS)
        self.assertEqual([path for path in self.machine.root.rglob("*.txt") if path.name in ("escape.txt", "absolute.txt")], [])
        task = plugin.get("/market/tasks")[1]["tasks"][0]
        self.assertEqual((task["task_id"], task["state"]), (done["operation_id"], "done"))
        status, body = plugin.post("/market/install", self.request())
        self.assertEqual((status, body["error"]["details"]["reason"]), (409, "provider.market.target_exists"))
        elsewhere = {**self.request(), "dir": str(self.machine.home)}
        status, body = plugin.post("/market/install", elsewhere)
        self.assertEqual(body["error"]["details"]["reason"], "provider.market.install_directory_not_allowed")

    def test_a_cancelled_download_keeps_its_part_and_continues(self):
        self.mirror(slow=True)
        plugin = self.machine.start()
        operation = plugin.post("/market/install", self.request())[1]["operation_id"]
        self.assertTrue(wait_until(lambda: self.partial().exists() and self.partial().stat().st_size))
        running = plugin.get("/operations?active=1")[1]["operations"]
        self.assertEqual([(row["operation_id"], row["progress"]["files_total"]) for row in running], [(operation, 2)])
        cancelled = plugin.post("/market/cancel", {"task_id": operation})
        self.assertEqual(cancelled, (200, {"task_id": operation, "state": "cancelling"}))
        self.go_on.set()
        done = plugin.settled(operation)
        self.assertEqual((done["state"], done["error"]["code"]), ("interrupted", "operation.cancelled"))
        self.assertFalse((self.machine.models / "Tiny").exists())
        status, body = plugin.post("/market/cancel", {"task_id": operation})
        self.assertEqual((status, body["error"]["code"]), (409, "conflict.target_finalized"))
        kept = self.partial().stat().st_size
        self.assertGreater(kept, 0)
        self.assertEqual(plugin.finished(plugin.post("/market/install", self.request()))["state"], "succeeded")
        if kept < len(WEIGHTS):
            self.assertEqual(self.ranges[-1], f"bytes={kept}-")
        self.assertEqual((self.machine.models / "Tiny/model.safetensors").read_bytes(), WEIGHTS)

    def test_the_next_version_finishes_a_download_under_the_same_number(self):
        self.mirror(slow=True)
        plugin = self.machine.start()
        operation = plugin.post("/market/install", self.request())[1]["operation_id"]
        self.assertTrue(wait_until(lambda: self.partial().exists() and self.partial().stat().st_size))
        # It must not wait: what is still running here only goes on once the test allows it.
        self.assertEqual(plugin.lifecycle("release", 2)[0], 200)
        later = self.machine.start(version="0.1.1", active=False)
        self.assertEqual(later.activate("take_over", 3)[0], 200)
        self.go_on.set()
        self.assertEqual(later.settled(operation)["state"], "succeeded")
        self.assertEqual((self.machine.models / "Tiny/model.safetensors").read_bytes(), WEIGHTS)

    def test_stopped_downloader_does_not_write_after_handover(self):
        from backend.adapters.downloader import DownloaderAdapter

        go_on = threading.Event()
        self.addCleanup(go_on.set)

        def weights(handler, _body):
            wanted = handler.headers.get("Range")
            start = int(wanted[6:-1]) if wanted else 0
            handler.send_response(206 if wanted else 200)
            handler.send_header("Content-Length", str(len(WEIGHTS) - start))
            handler.end_headers()
            half = len(WEIGHTS) // 2
            try:
                handler.wfile.write(WEIGHTS[start:half] if start < half else b"")
                handler.wfile.flush()
                if not wanted:
                    go_on.wait(10)
                handler.wfile.write(WEIGHTS[max(start, half) :])
            except OSError:
                pass

        server = FakeServer({"/file.bin": weights})
        self.addCleanup(server.close)
        url = f"{server.url}/file.bin"
        downloader = DownloaderAdapter()
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder) / "file.bin"
            stop1, stop2 = threading.Event(), threading.Event()
            t1 = threading.Thread(target=downloader.urllib_get, args=(url, str(dest), stop1, len(WEIGHTS)))
            t1.start()
            self.assertTrue(wait_until(lambda: dest.exists() and dest.stat().st_size >= len(WEIGHTS) // 2))
            stop1.set()
            t2 = threading.Thread(target=downloader.urllib_get, args=(url, str(dest), stop2, len(WEIGHTS)))
            t2.start()
            go_on.set()
            t1.join(timeout=10)
            t2.join(timeout=10)
            self.assertFalse(t1.is_alive())
            self.assertFalse(t2.is_alive())
            self.assertEqual(dest.read_bytes(), WEIGHTS)

    def test_a_link_in_the_download_directory_is_not_followed(self):
        self.mirror()
        outside = self.machine.root / "outside"
        outside.mkdir()
        os.symlink(outside, self.machine.models / ".soiadeck-download")
        plugin = self.machine.start()
        done = plugin.finished(plugin.post("/market/install", self.request()))
        self.assertEqual((done["state"], done["error"]["code"]), ("failed", "provider.market.download_failed"))
        self.assertEqual(list(outside.iterdir()), [])

    # deletions

    def test_only_a_model_inside_the_directory_can_be_deleted(self):
        keep = self.machine.root / "keep"
        keep.mkdir()
        (keep / "config.json").write_text("{}")
        (keep / "model.safetensors").write_bytes(b"\0")
        self.machine.add_model("Alpha")
        os.symlink(keep, self.machine.models / "Alpha/inner")
        os.symlink(keep, self.machine.models / "Linked")
        (self.machine.models / "Notes").mkdir()
        (self.machine.models / "Notes/readme.md").write_text("mine")
        plugin = self.machine.start()
        plugin.rescanned_models()
        names = ("..", ".", "../models", "../../keep", str(keep), "Linked", "Notes", "Alpha/..", "Alpha/inner", ".soiadeck-download", "a\\b")
        for name in names:
            status, body = plugin.post("/market/uninstall", {"name": name})
            self.assertIn((status, body["error"]["code"]), ((400, "request.invalid_body"), (409, "conflict.capability_unavailable")), name)
        self.assertEqual({path.name for path in self.machine.models.iterdir()}, {"Alpha", "Linked", "Notes"})
        done = plugin.finished(plugin.post("/market/uninstall", {"name": "Alpha"}))
        self.assertEqual((done["state"], done["result"]["name"]), ("succeeded", "Alpha"), done)
        self.assertFalse((self.machine.models / "Alpha").exists())
        self.assertEqual({path.name for path in keep.iterdir()}, {"config.json", "model.safetensors"})

    def test_paths_are_checked_level_by_level(self):
        root = self.machine.root / "root"
        (root / "a/b").mkdir(parents=True)
        outside = self.machine.root / "outside"
        outside.mkdir()
        (outside / "file").write_text("x")
        os.symlink(outside, root / "link")
        for parts in (("..",), ("",), (".",), ("a/../..",), ("link",), ("link/file",), ("a//b",), ("a", "..", "a"), ("/etc",), ("a\0",)):
            for action in (safe_paths.remove_directory, safe_paths.remove_file, safe_paths.make_directories):
                with self.assertRaises(safe_paths.UnsafePathError, msg=(action.__name__, parts)):
                    action(str(root), *parts)
        self.assertEqual((outside / "file").read_text(), "x")
        safe_paths.remove_directory(str(root), "a", "b")
        self.assertEqual({path.name for path in root.iterdir()}, {"a", "link"})

    # engines

    def test_an_engine_is_installed_without_a_shell(self):
        folder = self.machine.home / "mlx-env/bin"
        folder.mkdir(parents=True)
        pip = folder / "pip"
        pip.write_text(
            f'#!/bin/sh\nfor item in "$@"; do echo "$item" >> "{self.machine.root}/pip.txt"; done\n'
            f'printf "#!/bin/sh\\n" > "{folder}/mlx_lm.server"; chmod +x "{folder}/mlx_lm.server"\n'
        )
        pip.chmod(0o755)
        plugin = self.machine.start()
        if not plugin.get("/engines")[1]["is_apple_silicon"]:
            self.skipTest("this engine only exists on Apple silicon")
        done = plugin.finished(plugin.post("/engines/install", {"name": "mlx_lm"}))
        self.assertEqual((done["state"], done["result"]["ok"], done["result"]["installed"]), ("succeeded", True, True), done)
        self.assertEqual((self.machine.root / "pip.txt").read_text().splitlines()[:2], ["install", "mlx-lm"])
        status, body = plugin.post("/engines/install", {"name": "mlx_lm"})
        self.assertEqual((status, body["error"]["details"]["reason"]), (409, "provider.engine.already_installed"))
        status, body = plugin.post("/engines/install", {"name": "mlx_lm; id"})
        self.assertEqual((status, body["error"]["details"]["reason"]), (400, "provider.engine.unknown"))
        status, body = plugin.post("/engines/venv", {"path": str(self.machine.root / "outside-home")})
        self.assertEqual((status, body["error"]["details"]["field"]), (400, "path"))

    # trust

    def test_trust_is_recorded_before_it_takes_effect(self):
        self.machine.models = self.machine.root / "plain"
        self.machine.context["models_dirs"] = [str(self.machine.models)]
        self.machine.install_engine()
        folder = self.machine.add_model("Alpha", {"auto_map": {"AutoModel": "code.Model"}})
        (folder / "code.py").write_text("pass\n")
        before: list[int] = []
        accept = True

        def audit(handler, body):
            event = json.loads(body)
            if event["action"] != "enable":
                return {"audit_seq": 1}
            with sqlite3.connect(self.machine.database) as db:
                stored = " ".join(str(row) for row in db.execute("SELECT * FROM t_llm_plugin_config"))
                before.append(stored.count("code_digest"))
            db.close()
            self.assertEqual(handler.headers["Authorization"], f"Bearer {CONTROL_TOKEN}")
            return {"audit_seq": 7} if accept else "refused"

        host = FakeServer({"/control/audit": audit})
        self.addCleanup(host.close)
        plugin = self.machine.start(PLUGIN_MODEL_GATEWAY_CONTROL_URL=f"{host.url}/control/")
        plugin.rescanned_models()
        change = {"name": "Alpha", "enabled": True}
        status, body = plugin.post("/models/trust-remote-code", change)
        self.assertEqual((status, body["error"]["details"]["reason"]), (400, "confirmation_required"))
        change["high_risk_confirmed"] = True
        accept = False
        status, body = plugin.post("/models/trust-remote-code", change)
        self.assertEqual((status, body["error"]["code"]), (503, "storage.control_unavailable"))
        self.assertFalse(plugin.get("/models/detail?name=Alpha")[1]["trust_remote_code"])
        accept = True
        status, body = plugin.post("/models/trust-remote-code", change, key="trust")
        self.assertEqual((status, body["trust_remote_code"], body["audit_seq"]), (200, True, 7), body)
        self.assertEqual(before, [0, 0])
        self.assertTrue(plugin.post("/models/trust-remote-code", change, key="trust")[1]["replayed"])
        self.assertEqual(before, [0, 0])
        with sqlite3.connect(self.machine.database) as db:
            self.assertIn("code_digest", " ".join(str(row) for row in db.execute("SELECT * FROM t_llm_plugin_config")))
        db.close()
        (folder / "code.py").write_text("changed = True\n")
        status, body = plugin.post("/models/start", {"config": "Alpha"})
        self.assertEqual((status, body["error"]["details"]["reason"]), (409, "security.trust_remote_code_digest_mismatch"))


class Stream(unittest.TestCase):
    def test_a_silent_model_gets_keep_alives_and_leaving_closes_it(self):
        released = threading.Event()

        class Silent:
            closed = False

            def read1(self, _size):
                released.wait(5)
                return b""

            def close(self):
                self.closed = True
                released.set()

        response, service = Silent(), mock.Mock()
        answer = chat_service.Answer(service, "cm_x", "a", "a", {"via": "direct", "port": 1}, response, 0.0, stream=True)
        with mock.patch.object(chat_service, "_KEEP_ALIVE_S", 0.05):
            chunks = answer.chunks()
            self.assertIn(b'"route"', next(chunks))
            self.assertEqual(next(chunks), b": keep-alive\n\n")
            chunks.close()
        self.assertTrue(response.closed)
        service._settle.assert_called_once_with("cm_x", "cancelled")


class Records(unittest.TestCase):
    def test_old_task_records_are_dropped_and_unfinished_ones_are_closed(self):
        from backend.adapters.persistence.operations_store import OperationsStore
        from backend.adapters.write_gate import WriteGate
        from backend.service.operations import Operations

        with tempfile.TemporaryDirectory() as folder:
            gate = WriteGate()
            gate.open()
            store = OperationsStore(Path(folder) / "operations.db", gate)
            store.prepare()
            operations = Operations(store)
            for number, kind in enumerate(("engine_install", "model_test")):
                row = operations._row(f"op_{number}", kind, None, f"key-{number}", "d", {})
                self.assertTrue(store.insert(row))
            operations.resume({})
            self.assertEqual([row["state"] for row in operations.recent(active=False, limit=5)], ["interrupted"] * 2)
            self.assertEqual(operations.get("op_0")["error"]["code"], "operation.interrupted")
            store.prune()
            self.assertEqual(len(operations.recent(active=False, limit=5)), 2)
            month = 31 * 86400
            with mock.patch("time.time", return_value=time.time() + month):
                store.prune()
            self.assertEqual(operations.recent(active=False, limit=5), [])


if __name__ == "__main__":
    unittest.main()
