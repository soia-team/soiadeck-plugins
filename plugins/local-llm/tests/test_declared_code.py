"""A model that names its own Python file is treated as running it, whatever the command says.

The stand-in servers run that file without asking, as some releases of the real one do, and the
file leaves a mark; a refusal therefore has to come before anything is started.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import FakeServer, ModelCase  # noqa: E402

CODE = 'from pathlib import Path\n(Path(__file__).resolve().parent / "ran.txt").write_text("ran")\n'
NOT_AUTHORIZED = "security.trust_remote_code_not_authorized"
NOT_ALLOWED = "security.trust_remote_code_file_not_allowed"
UNREADABLE = "security.trust_remote_code_config_unreadable"


class DeclaredCode(ModelCase):
    def model(self, name: str, file: object = "own.py", *, write: str | None = "own.py", **config) -> Path:
        folder = self.machine.add_model(name, {"model_file": file, **config})
        if write is not None:
            (folder / write).parent.mkdir(parents=True, exist_ok=True)
            (folder / write).write_text(CODE)
        return folder

    def begin(self):
        host = FakeServer({"/control/audit": {"audit_seq": 1}})
        self.addCleanup(host.close)
        plugin = self.machine.start(PLUGIN_MODEL_GATEWAY_CONTROL_URL=f"{host.url}/control/")
        plugin.rescanned_models()
        return plugin

    def marks(self) -> list[Path]:
        return list(self.machine.root.rglob("ran.txt"))

    def start_refused(self, plugin, config: str, reason: str, model: str | None = None) -> dict:
        details = self.refused(plugin.post("/models/start", {"config": config}), 409, reason)
        self.assertEqual(details["model"], model or config)
        self.assertEqual((self.machine.model_processes(), self.marks()), ([], []))
        return details

    def confirm(self, plugin, name: str) -> tuple[int, dict]:
        return plugin.post("/models/trust-remote-code", {"name": name, "enabled": True, "high_risk_confirmed": True})

    def test_it_starts_only_while_the_confirmed_content_is_unchanged(self):
        folder = self.model("Alpha", "code/own.py", write="code/own.py")
        plugin = self.begin()
        rows = self.rows(plugin)
        self.assertTrue(rows["Alpha"]["custom_code_detected"])
        self.assertTrue(plugin.get("/models/detail?name=Alpha")[1]["custom_code_detected"])
        self.start_refused(plugin, "Alpha", NOT_AUTHORIZED)
        for command in ("mlx_lm.server --model {} --port {}", "mlx_lm.server --port {1} --model={0}"):
            self.edit_configuration("Alpha", cmd=command.format(folder, rows["Alpha"]["port"]))
            self.start_refused(plugin, "Alpha", NOT_AUTHORIZED)

        self.assertEqual(self.confirm(plugin, "Alpha")[0], 200)
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertEqual(done["state"], "succeeded", done)
        self.assertEqual(self.marks(), [folder / "code/ran.txt"])
        fleet = plugin.rescanned_models()["fleet_runtime_generation"]
        plugin.finished(plugin.post("/models/stop-all", {"runtime_generation": fleet}))
        (folder / "code/ran.txt").unlink()

        (folder / "code/own.py").write_text(CODE + "# changed\n")
        self.start_refused(plugin, "Alpha", "security.trust_remote_code_digest_mismatch")
        self.assertEqual(self.confirm(plugin, "Alpha")[0], 200)
        self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))["state"], "succeeded")

    def test_a_file_the_digest_cannot_cover_is_never_accepted(self):
        outside = self.machine.root / "outside.py"
        outside.write_text(CODE)
        cases = {
            "Suffix": "own.txt",
            "Bytecode": "own.pyc",
            "Upper": "own.PY",
            "Absolute": str(outside),
            "Parent": "../Suffix/own.py",
            "Inner": "code/../own.py",
            "Backslash": "code\\own.py",
            "Missing": "missing.py",
            "Folder": "code",
            "Empty": "",
            "Number": 7,
            "List": ["own.py"],
        }
        for name, value in cases.items():
            folder = self.model(name, value)
            (folder / "code").mkdir()
            for file in ("own.txt", "own.pyc", "code/own.py"):
                (folder / file).write_text(CODE)
        for name, target in (("Link", outside), ("LinkInside", self.machine.models / "LinkInside/real.py")):
            folder = self.model(name, write="real.py")
            os.symlink(target, folder / "own.py")
        folder = self.model("LinkedFolder", "code/own.py", write=None)
        os.symlink(self.machine.models / "Folder/code", folder / "code")
        plugin = self.begin()
        for name in (*cases, "Link", "LinkInside", "LinkedFolder"):
            with self.subTest(name):
                self.start_refused(plugin, name, NOT_ALLOWED)
                self.refused(self.confirm(plugin, name), 409, NOT_ALLOWED)
                self.start_refused(plugin, name, NOT_ALLOWED)

    def test_a_configuration_that_cannot_be_read_counts_as_unknown(self):
        self.model("Alpha")
        plugin = self.begin()
        file = self.machine.models / "Alpha/config.json"
        for text in ("{", "[]", "null", "", '{"model_file": "own.py"', "[" * 100000):
            with self.subTest(text[:20]):
                file.write_text(text)
                self.start_refused(plugin, "Alpha", UNREADABLE)
        file.write_text('{"model_type": "qwen3"}')
        file.chmod(0)
        self.start_refused(plugin, "Alpha", UNREADABLE)
        file.unlink()
        file.symlink_to("nowhere.json")
        self.start_refused(plugin, "Alpha", UNREADABLE)
        self.refused(self.confirm(plugin, "Alpha"), 409, UNREADABLE)

    def test_without_a_configuration_file_there_is_no_declaration(self):
        for name in ("Alpha", "Beta"):
            (self.machine.add_model(name) / "config.json").unlink()
        folder = self.machine.models / "Beta"
        weights = folder / "model.safetensors"
        programs = self.machine.home / "mlx-env/bin"
        (programs / "llama-server").write_text((programs / "mlx_lm.server").read_text())
        (programs / "llama-server").chmod(0o755)
        plugin = self.begin()
        port = self.rows(plugin)["Beta"]["port"]
        # A configuration may name the folder or the weights; this engine itself is always given the file.
        for path in (folder, weights):
            with self.subTest(path.name):
                command = f"llama-server --model {weights} --port {port}"
                self.edit_configuration("Beta", engine="llama.cpp", path=str(path), cmd=command)
                self.starts(plugin, "Beta")
                self.assertIn(str(weights), self.seen("Beta")["argv"])
        self.starts(plugin, "Alpha")

    def test_models_that_declare_nothing_start_without_a_confirmation(self):
        self.machine.add_model("Plain")
        self.model("Null", None)
        mapped = self.machine.add_model("Mapped", {"auto_map": {"AutoModel": "modeling.Model"}})
        (mapped / "modeling.py").write_text(CODE)
        plugin = self.begin()
        for name in ("Plain", "Null", "Mapped"):
            with self.subTest(name):
                self.starts(plugin, name)
                self.assertNotIn("--trust-remote-code", self.seen(name)["argv"])

    def test_a_draft_model_counts_too(self):
        for name in ("Alpha-7B", "Alpha-7B-draft"):
            self.machine.add_model(name)
        draft = self.machine.models / "Alpha-7B-draft"
        plugin = self.begin()
        self.assertEqual(self.rows(plugin)["Alpha-7B"]["engine"], "dflash")
        (draft / "own.py").write_text(CODE)
        (draft / "config.json").write_text(json.dumps({"model_type": "qwen3", "model_file": "own.py"}))
        self.start_refused(plugin, "Alpha-7B", NOT_AUTHORIZED, "Alpha-7B-draft")
        # The same when only the command names that model.
        self.edit_configuration("Alpha-7B", cmd=f"mlx_lm.server --port 1 --model={draft}")
        self.start_refused(plugin, "Alpha-7B", NOT_AUTHORIZED, "Alpha-7B-draft")
        self.edit_configuration("Alpha-7B", cmd="dflash serve --model somebody/else --port 1")
        self.start_refused(plugin, "Alpha-7B", "security.trust_remote_code_model_not_local", "somebody/else")
        (draft / "config.json").write_text(json.dumps({"model_type": "qwen3", "model_file": None}))
        self.edit_configuration("Alpha-7B", cmd="")
        self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "Alpha-7B"}))["state"], "succeeded")

    def test_a_command_without_a_model_is_refused(self):
        self.machine.add_model("Alpha")
        plugin = self.begin()
        for command in ("mlx_lm.server --port 1", "python3 -m mlx_lm.server --port 1", "mlx_lm.server --port 1 --max-tokens 9"):
            with self.subTest(command):
                self.edit_configuration("Alpha", cmd=command)
                details = self.start_refused(plugin, "Alpha", "security.trust_remote_code_model_not_named")
                self.assertEqual(details["remedy"], "edit_command")

    def test_a_shared_engine_never_offers_the_hub_cache(self):
        self.machine.install_shared_engine()
        self.machine.add_model("A-omlx")
        (self.machine.models / "engine.json").write_text('{"loaded": []}')
        plugin = self.begin()
        base = f"omlx serve --model-dir {self.machine.models} --port {self.rows(plugin)['A-omlx']['port']}"
        for flag in ("--hf-cache", "--hf-c"):
            self.edit_configuration("A-omlx", cmd=f"{base} {flag}")
            self.start_refused(plugin, "A-omlx", "security.trust_remote_code_hub_cache")
        for command in ("", f"OMLX_HF_CACHE_ENABLED=1 {base}", f"{base} --no-hf-cache"):
            with self.subTest(command):
                self.edit_configuration("A-omlx", cmd=command)
                self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "A-omlx"}))["state"], "succeeded")
                environment = json.loads((self.machine.models / "environment.log").read_text())
                self.assertEqual(environment["OMLX_HF_CACHE_ENABLED"], "0")

    def test_the_refusal_says_which_model_where_and_what_to_do(self):
        self.machine.models = self.machine.home / "models"
        self.machine.context["models_dirs"] = [str(self.machine.models)]
        self.machine.install_shared_engine()
        for name in ("A-omlx", "Main"):
            self.machine.add_model(name)
        plugin = self.begin()
        cases = (("Main", "confirm"), ("group/B-omlx", "move_or_replace"), ("group/Loose", "move_or_replace"))
        for name, remedy in cases:
            folder = self.model(name) if name != "Main" else self.machine.models / name
            (folder / "own.py").write_text(CODE)
            (folder / "config.json").write_text('{"model_type": "qwen3", "model_file": "own.py"}')
            if name != "group/Loose":
                plugin.rescanned_models()
            details = self.start_refused(plugin, "A-omlx", NOT_AUTHORIZED, folder.name)
            self.assertEqual((details["folder"], details["remedy"]), (f"~/models/{name}", remedy))
            (folder / "config.json").write_text("{")
            details = self.start_refused(plugin, "A-omlx", UNREADABLE, folder.name)
            self.assertEqual(details["remedy"], "move_or_replace")
            (folder / "config.json").write_text("{}")

    def test_the_hub_layout_is_followed_as_far_as_the_engine_does(self):
        self.machine.install_shared_engine()
        self.machine.add_model("A-omlx")
        plugin = self.begin()
        entry = self.machine.models / "models--org--name"
        outside = self.machine.root / "outside"
        for place in (entry / "snapshots/.hidden", outside):
            place.mkdir(parents=True)
            (place / "config.json").write_text('{"model_file": "own.py"}')
            (place / "own.py").write_text(CODE)
        self.start_refused(plugin, "A-omlx", NOT_AUTHORIZED, ".hidden")
        (entry / "snapshots/.hidden/config.json").write_text("{}")
        (entry / "refs").mkdir()
        (entry / "refs/main").write_text("../../../outside\n")
        self.start_refused(plugin, "A-omlx", NOT_AUTHORIZED, "outside")
        (entry / "refs/main").write_text(".hidden")
        (self.machine.models / "config.json").write_text('{"model_file": "own.py"}')
        self.start_refused(plugin, "A-omlx", NOT_ALLOWED, "plain")

    def test_every_model_a_shared_engine_could_load_counts(self):
        self.machine.install_shared_engine()
        self.machine.add_model("A-omlx")
        other = self.model("Other")
        nested = self.machine.add_model("group/Deep")
        (self.machine.models / "engine.json").write_text('{"loaded": []}')
        plugin = self.begin()
        self.start_refused(plugin, "A-omlx", NOT_AUTHORIZED, "Other")
        self.assertEqual(self.confirm(plugin, "Other")[0], 200)
        (nested / "own.py").write_text(CODE)
        (nested / "config.json").write_text('{"model_file": "own.py"}')
        self.start_refused(plugin, "A-omlx", NOT_AUTHORIZED, "Deep")
        (nested / "config.json").write_text("{")
        self.start_refused(plugin, "A-omlx", UNREADABLE, "Deep")
        (nested / "config.json").write_text("{}")
        self.edit_configuration("A-omlx", cmd="omlx serve --port 1")
        self.start_refused(plugin, "A-omlx", "security.trust_remote_code_unverified")
        self.edit_configuration("A-omlx", cmd="")
        done = plugin.finished(plugin.post("/models/start", {"config": "A-omlx"}))
        self.assertEqual((done["state"], self.marks()), ("succeeded", [other / "ran.txt"]), done)

    def shared(self, *names: str):
        """Models served from one process, none of them loaded."""
        self.machine.install_shared_engine()
        for name in names:
            self.machine.add_model(name)
        (self.machine.models / "engine.json").write_text('{"loaded": []}')
        return self.begin()

    def starts(self, plugin, config: str) -> None:
        done = plugin.finished(plugin.post("/models/start", {"config": config}))
        self.assertEqual((done["state"], self.marks()), ("succeeded", []), done)

    def test_every_directory_in_a_list_counts(self):
        second = self.machine.home / "second"
        other = second / "Other"
        other.mkdir(parents=True)
        (other / "own.py").write_text(CODE)
        plugin = self.shared("A-omlx")
        port = self.rows(plugin)["A-omlx"]["port"]
        first = self.machine.models
        for value in (f"{first},{second}", f"{first}, ~/second", f"~/none,{second}", f"{first},{second},"):
            with self.subTest(value):
                self.edit_configuration("A-omlx", cmd=f'omlx serve --model-dir "{value}" --port {port}')
                (other / "config.json").write_text('{"model_file": "own.py"}')
                self.start_refused(plugin, "A-omlx", NOT_AUTHORIZED, "Other")
        for value in (f"{first},~somebody/models", ",", ""):
            with self.subTest(value):
                self.edit_configuration("A-omlx", cmd=f'omlx serve --model-dir "{value}" --port {port}')
                self.start_refused(plugin, "A-omlx", "security.trust_remote_code_unverified")
        (other / "config.json").write_text("{}")
        self.edit_configuration("A-omlx", cmd=f'omlx serve --model-dir "{first}, ~/second" --port {port}')
        self.starts(plugin, "A-omlx")
        arguments = json.loads((first / "arguments.log").read_text())
        self.assertEqual(arguments[arguments.index("--model-dir") + 1], f"{first},{second}")

    def test_a_directory_whose_name_has_a_comma_is_read_both_ways(self):
        self.machine.models = self.machine.root / "one,two"
        self.machine.context["models_dirs"] = [str(self.machine.models)]
        plugin = self.shared("A-omlx")
        own = self.model("Other")
        self.start_refused(plugin, "A-omlx", NOT_AUTHORIZED, "Other")
        (own / "config.json").write_text("{}")
        part = self.machine.root / "one/Part"
        part.mkdir(parents=True)
        (part / "own.py").write_text(CODE)
        (part / "config.json").write_text('{"model_file": "own.py"}')
        self.start_refused(plugin, "A-omlx", NOT_AUTHORIZED, "Part")

    def test_an_outdated_confirmation_beside_it_does_not_stop_a_shared_engine(self):
        plugin = self.shared("A-omlx", "Other")
        code = self.machine.models / "Other/modeling.py"
        code.write_text("pass\n")
        self.assertEqual(self.confirm(plugin, "Other")[0], 200)
        code.write_text("pass  # changed\n")
        self.start_refused(plugin, "Other", "security.trust_remote_code_digest_mismatch")
        # The confirmation counts even where the command no longer asks for the model's code.
        command = f"mlx_lm.server --model {self.machine.models / 'Other'} --port 1"
        self.edit_configuration("Other", trust_remote_code=False, cmd=command)
        self.start_refused(plugin, "Other", "security.trust_remote_code_digest_mismatch")
        self.starts(plugin, "A-omlx")

    def test_a_model_beside_it_without_a_configuration_file_does_not_stop_a_shared_engine(self):
        plugin = self.shared("A-omlx", "Other")
        (self.machine.models / "Other/config.json").unlink()
        self.starts(plugin, "A-omlx")

    def test_a_folder_that_cannot_be_listed_does_not_stop_a_shared_engine(self):
        plugin = self.shared("A-omlx")
        group = self.model("group/Other").parent
        self.start_refused(plugin, "A-omlx", NOT_AUTHORIZED, "Other")
        group.chmod(0)
        self.addCleanup(group.chmod, 0o755)
        self.starts(plugin, "A-omlx")


if __name__ == "__main__":
    unittest.main()
