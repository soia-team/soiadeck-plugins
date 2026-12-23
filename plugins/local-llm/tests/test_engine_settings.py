"""A shared engine started here keeps its settings to itself and leaves the user's own alone."""

from __future__ import annotations

import json
from pathlib import Path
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

    def test_a_directory_that_is_not_ours_alone_is_not_used(self):
        outside = self.machine.root / "outside"
        outside.mkdir()
        (self.machine.plugin / "data/omlx").symlink_to(outside)
        done = self.plugin.post("/models/start", {"config": "A-omlx"})
        self.refused(done, 409, "provider.model.settings_unavailable")
        self.assertEqual((list(outside.iterdir()), self.machine.model_processes()), ([], []))


if __name__ == "__main__":
    unittest.main()
