#!/usr/bin/env python3
"""Self-contained validation and packaging tests for soiadeck-theme-official-pack."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
import zipfile

PLUGIN_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PLUGIN_DIR.parents[1]
sys.path.insert(0, str(REPO_ROOT / "tools"))

import build_package  # noqa: E402
import verify_repo  # noqa: E402


class ThemePackOfficialTests(unittest.TestCase):
    def test_manifest_and_theme_pack_structure(self) -> None:
        manifest = json.loads((PLUGIN_DIR / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], "soiadeck.plugin-manifest/v2")
        self.assertEqual(manifest["plugin_id"], "soiadeck-theme-official-pack")
        self.assertEqual(manifest["runtime"], "none")
        self.assertEqual(manifest["interfaces"], [])
        self.assertEqual(
            [item["contribution_type"] for item in manifest["contributions"]],
            ["theme_pack"],
        )

        theme_dir = PLUGIN_DIR / "themes" / "official-solstice"
        theme_manifest = json.loads((theme_dir / "soiadeck-theme.json").read_text(encoding="utf-8"))
        self.assertEqual(theme_manifest["schema"], "soiadeck.theme-pack/v1")
        self.assertEqual(theme_manifest["theme_id"], "official-solstice")
        self.assertEqual(theme_manifest["modes"], ["light", "dark"])
        for rel in (theme_manifest["scene"]["file"], theme_manifest["scene"]["file_dark"]):
            svg_path = theme_dir / rel
            self.assertTrue(svg_path.is_file(), f"Missing SVG asset {rel}")
            svg_text = svg_path.read_text(encoding="utf-8")
            for pattern in verify_repo.SVG_UNSAFE_PATTERNS:
                self.assertIsNone(
                    pattern.search(svg_text),
                    f"Unsafe SVG pattern matched in {rel}",
                )

        zh_locale = json.loads((PLUGIN_DIR / "locales" / "zh-CN.json").read_text(encoding="utf-8"))
        en_locale = json.loads((PLUGIN_DIR / "locales" / "en-US.json").read_text(encoding="utf-8"))
        self.assertIn(manifest["display_name_key"], zh_locale)
        self.assertIn(manifest["display_name_key"], en_locale)
        self.assertIn(manifest["description_key"], zh_locale)
        self.assertIn(manifest["description_key"], en_locale)

    def test_deterministic_package_build_contains_theme_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            result = build_package.build_plugin_package(PLUGIN_DIR, Path(tmp))
            zip_path = Path(result["zip_path"])
            self.assertTrue(zip_path.is_file())
            self.assertEqual(result["plugin_id"], "soiadeck-theme-official-pack")
            self.assertTrue(re.fullmatch(r"[0-9a-f]{64}", str(result["archive_sha256"])))
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("soiadeck-plugin.json", names)
                self.assertIn("themes/official-solstice/soiadeck-theme.json", names)
                self.assertIn("themes/official-solstice/scene.svg", names)
                self.assertIn("themes/official-solstice/scene-dark.svg", names)


if __name__ == "__main__":
    unittest.main()
