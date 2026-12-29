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
                self.assertFalse(any(name.endswith(".py") for name in names))

    def test_install_enable_load_disable_uninstall_zero_residue(self) -> None:
        import hashlib
        import shutil
        import xml.etree.ElementTree as ET

        expected_locales = ("zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE")
        with tempfile.TemporaryDirectory(prefix="theme-pack-smoke-") as tmp:
            sandbox = Path(tmp)
            build_a = sandbox / "build_a"
            build_b = sandbox / "build_b"
            plugins_root = sandbox / "plugins"
            install_dir = plugins_root / "soiadeck-theme-official-pack"
            plugins_root.mkdir(parents=True)

            res_a = build_package.build_plugin_package(PLUGIN_DIR, build_a)
            res_b = build_package.build_plugin_package(PLUGIN_DIR, build_b)
            self.assertEqual(res_a["archive_sha256"], res_b["archive_sha256"])
            self.assertEqual(res_a["package_digest"], res_b["package_digest"])

            install_dir.mkdir(parents=True)
            with zipfile.ZipFile(Path(str(res_a["zip_path"])), "r") as zf:
                zf.extractall(install_dir)

            checksums = (install_dir / "checksums.txt").read_text(encoding="utf-8").splitlines()
            self.assertTrue(checksums)
            for line in checksums:
                expected_hex, rel_path = line.split("  ", 1)
                actual_hex = hashlib.sha256((install_dir / rel_path).read_bytes()).hexdigest()
                self.assertEqual(actual_hex, expected_hex, rel_path)

            manifest = json.loads((install_dir / "soiadeck-plugin.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["runtime"], "none")
            self.assertEqual(manifest["entrypoints"], {"backend": "", "web": ""})
            self.assertEqual(manifest["interfaces"], [])
            self.assertEqual(list(install_dir.rglob("*.py")), [])

            for locale in expected_locales:
                locale_doc = json.loads((install_dir / "locales" / f"{locale}.json").read_text(encoding="utf-8"))
                self.assertTrue(str(locale_doc.get(manifest["display_name_key"]) or "").strip())
                self.assertTrue(str(locale_doc.get(manifest["description_key"]) or "").strip())

            # Simulate enabling and loading the declared theme_pack contribution.
            registry: dict[str, dict[str, object]] = {}
            for contrib in manifest["contributions"]:
                self.assertEqual(contrib["contribution_type"], "theme_pack")
                theme_dir = install_dir / "themes" / "official-solstice"
                theme_doc = json.loads((theme_dir / "soiadeck-theme.json").read_text(encoding="utf-8"))
                for locale in expected_locales:
                    self.assertTrue(str(theme_doc["name"].get(locale) or "").strip())
                    self.assertTrue(str(theme_doc["hint"].get(locale) or "").strip())
                light_colors = theme_doc["colors"]["light"]
                dark_colors = theme_doc["colors"]["dark"]
                self.assertEqual(set(light_colors), set(dark_colors))
                for mode_name, palette in (("light", light_colors), ("dark", dark_colors)):
                    for token, color in palette.items():
                        self.assertRegex(str(color), r"^#[0-9A-Fa-f]{6}$", f"{mode_name}.{token}")
                loaded_svgs: dict[str, str] = {}
                for scene_key in ("file", "file_dark"):
                    rel_svg = theme_doc["scene"][scene_key]
                    svg_text = (theme_dir / rel_svg).read_text(encoding="utf-8")
                    for pattern in verify_repo.SVG_UNSAFE_PATTERNS:
                        self.assertIsNone(pattern.search(svg_text), f"Unsafe SVG in {rel_svg}")
                    root = ET.fromstring(svg_text)
                    self.assertTrue(root.tag.endswith("svg"), f"Unexpected root tag {root.tag}")
                    loaded_svgs[scene_key] = rel_svg
                registry[contrib["contribution_id"]] = {
                    "theme_id": theme_doc["theme_id"],
                    "modes": theme_doc["modes"],
                    "scenes": loaded_svgs,
                }
            self.assertIn("soiadeck-theme-official-pack.theme.solstice", registry)

            # Simulate disabling and uninstalling with zero disk or registry residue.
            for contrib in manifest["contributions"]:
                registry.pop(contrib["contribution_id"], None)
            self.assertEqual(registry, {})
            shutil.rmtree(install_dir)
            self.assertEqual(list(plugins_root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
