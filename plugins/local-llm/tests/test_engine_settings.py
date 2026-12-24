"""A shared engine started here keeps its settings to itself and leaves the user's own alone."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness import ModelCase  # noqa: E402

REFUSED = "security.trust_remote_code_engine_settings"


class EngineSettings(ModelCase):
    def setUp(self):
        super().setUp()
        self.machine.install_shared_engine()
        for name in ("A-omlx", "B omlx"):
            self.machine.add_model(name)
        (self.machine.models / "engine.json").write_text('{"loaded": []}')
        self.plugin = self.machine.start()
        self.plugin.rescanned_models()

    def started(self, config: str) -> tuple[Path, dict]:
        """Start one and return the directory it was given."""
        done = self.plugin.finished(self.plugin.post("/models/start", {"config": config}))
        self.assertEqual(done["state"], "succeeded", done)
        seen = json.loads((self.machine.models / "environment.log").read_text())
        arguments = json.loads((self.machine.models / "arguments.log").read_text())
        self.assertEqual(arguments.count("--base-path"), 1)
        given = arguments[arguments.index("--base-path") + 1]
        # Parts of the engine only look at the environment.
        self.assertEqual((seen["OMLX_BASE_PATH"], seen["HOME"]), (given, given))
        return Path(given), seen

    def test_every_configuration_has_a_private_directory_of_its_own(self):
        root = (self.machine.plugin / "data/omlx").resolve()
        folders = {}
        for config in ("A-omlx", "B omlx"):
            folder, _seen = self.started(config)
            self.assertEqual(folder.parent, root)
            self.assertEqual([path.stat().st_mode & 0o777 for path in (root, folder)], [0o700, 0o700])
            (folder / "settings.json").write_text(config)
            folders[config] = folder
        self.assertEqual(len(set(folders.values())), 2)
        again, _seen = self.started("A-omlx")
        self.assertEqual((again, (again / "settings.json").read_text()), (folders["A-omlx"], "A-omlx"))
        self.assertFalse((self.machine.home / ".omlx").exists())

    def launched(self, config: str, free_gb: int) -> tuple[list[str], dict]:
        """Start one while the disk claims this much free space; return its arguments and the result."""
        (self.pretend / "free").write_text(str(free_gb << 30))
        done = self.plugin.finished(self.plugin.post("/models/start", {"config": config}))
        self.assertEqual(done["state"], "succeeded", done)
        return json.loads((self.machine.models / "arguments.log").read_text()), done["result"]

    def pretend_disk(self) -> None:
        """Restart the plugin where the free space is whatever a file says, so nothing has to fill a disk."""
        self.pretend = self.machine.root / "pretend"
        self.pretend.mkdir()
        (self.pretend / "sitecustomize.py").write_text(
            "import shutil\nfrom pathlib import Path\nreal = shutil.disk_usage\n"
            "shutil.disk_usage = lambda path: real(path)._replace(free=int(Path(__file__).with_name('free').read_text()))\n"
        )
        (self.pretend / "free").write_text(str(999 << 30))
        self.plugin.stop()
        self.plugin = self.machine.start(PYTHONPATH=str(self.pretend))
        self.plugin.rescanned_models()

    def test_its_disk_cache_has_a_limit_and_is_off_on_a_full_disk(self):
        self.pretend_disk()
        arguments, result = self.launched("A-omlx", 150)
        folder = Path(arguments[arguments.index("--base-path") + 1]) / "cache"
        self.assertEqual(arguments[-4:], ["--paged-ssd-cache-dir", str(folder), "--paged-ssd-cache-max-size", "40GB"])
        self.assertEqual((result["disk_cache"]["enabled"], result["disk_cache"]["limit_gb"]), (True, 40))
        self.assertIsNone(result["disk_cache"]["note"])

        arguments, result = self.launched("A-omlx", 149)
        self.assertEqual(arguments[-1], "--no-cache")
        self.assertFalse([item for item in arguments if item.startswith("--paged")])
        said = result["disk_cache"]
        self.assertEqual((said["enabled"], said["note_code"]), (False, "cache.disk_low"))
        self.assertEqual(said["note_args"], {"available": 149, "needed": 150})
        log = self.plugin.log.read_text()
        self.assertIn("disk cache off: config=A-omlx available_gb=149 needed_gb=150", log)

        # What the cache itself holds does not count against it; the file is sparse and takes no space.
        (folder / "0").mkdir(parents=True)
        with open(folder / "0/block.safetensors", "wb") as block:
            block.truncate(1 << 30)
        self.assertNotIn("--no-cache", self.launched("A-omlx", 149)[0])

    def test_a_command_that_decides_about_the_cache_is_left_alone(self):
        self.pretend_disk()
        port = self.rows(self.plugin)["A-omlx"]["port"]
        base = f"omlx serve --model-dir {self.machine.models} --port {port}"
        for own, free in (
            ("--paged-ssd-cache-max-size 5GB", 1),
            ("--paged-ssd-cache-max-size=5GB", 999),
            ("--paged-ssd-cache-max 5GB", 1),
            ("--no-cache", 999),
        ):
            with self.subTest(own):
                self.edit_configuration("A-omlx", cmd=f"{base} {own}")
                arguments, result = self.launched("A-omlx", free)
                added = arguments[: arguments.index("--base-path")]
                self.assertEqual([item for item in added if "cache" in item], [own.split()[0]])
                self.assertEqual(arguments[arguments.index("--base-path") + 2 :], [])
                self.assertIsNone(result["disk_cache"])
        # A directory of their own is kept and only gets the limit.
        elsewhere = self.machine.root / "their cache"
        self.edit_configuration("A-omlx", cmd=f"{base} --paged-ssd-cache-dir '{elsewhere}'")
        arguments, _result = self.launched("A-omlx", 1)
        self.assertEqual(arguments.count("--paged-ssd-cache-dir"), 1)
        self.assertEqual(arguments[-2:], ["--paged-ssd-cache-max-size", "40GB"])

    def test_a_command_cannot_point_somewhere_else(self):
        port = self.rows(self.plugin)["A-omlx"]["port"]
        base = f"omlx serve --model-dir {self.machine.models} --port {port}"
        for option in ("--base-path /tmp/x", "--base-path=/tmp/x", "--base-p /tmp/x", "--b /tmp/x"):
            with self.subTest(option):
                self.edit_configuration("A-omlx", cmd=f"{base} {option}")
                details = self.refused(self.plugin.post("/models/start", {"config": "A-omlx"}), 409, REFUSED)
                self.assertEqual(details["remedy"], "edit_command")
        self.assertEqual(self.machine.model_processes(), [])
        self.edit_configuration("A-omlx", cmd=f"OMLX_BASE_PATH='{self.machine.home}/.omlx' HOME='{self.machine.home}' {base}")
        folder, _seen = self.started("A-omlx")
        self.assertEqual(folder.parent, (self.machine.plugin / "data/omlx").resolve())

    def test_an_engine_installed_for_the_user_alone_finds_its_own_packages(self):
        # A virtual environment never looks there, so take the interpreter it was made from.
        python = getattr(sys, "_base_executable", sys.executable)
        base = self.machine.home / "Library/Python/x"
        asked = subprocess.run(
            [python, "-c", "import site; print(site.getusersitepackages())"],
            env={"PYTHONUSERBASE": str(base)},
            capture_output=True,
            text=True,
            check=True,
        )
        packages = Path(asked.stdout.strip())
        self.assertTrue(packages.is_relative_to(base))
        packages.mkdir(parents=True)
        venv = self.machine.home / "mlx-env/bin"
        source = (venv / "omlx-server").read_text().partition("\n")[2]
        (packages / "own_engine_package.py").write_text(source)
        (venv / "omlx").unlink()
        (base / "bin").mkdir()
        program = base / "bin/omlx"
        program.write_text(f"#!{python}\nimport own_engine_package\n")
        program.chmod(0o755)
        command = f"'{program}' serve --model-dir {self.machine.models} --port {self.rows(self.plugin)['A-omlx']['port']}"
        self.edit_configuration("A-omlx", cmd=command)
        _folder, seen = self.started("A-omlx")
        self.assertEqual(seen["PYTHONUSERBASE"], str(base))
        fleet = self.plugin.rescanned_models()["fleet_runtime_generation"]
        done = self.plugin.finished(self.plugin.post("/models/stop-all", {"runtime_generation": fleet}))
        self.assertEqual((done["state"], self.owned()), ("succeeded", []), done)

    def test_a_directory_that_is_not_ours_alone_is_not_used(self):
        outside = self.machine.root / "outside"
        outside.mkdir()
        (self.machine.plugin / "data/omlx").symlink_to(outside)
        done = self.plugin.post("/models/start", {"config": "A-omlx"})
        self.refused(done, 409, "provider.model.settings_unavailable")
        self.assertEqual((list(outside.iterdir()), self.machine.model_processes()), ([], []))


if __name__ == "__main__":
    unittest.main()
