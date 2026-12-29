"""Read-only consistency and hygiene checks for the 4 allowlisted legacy official plugins."""

from __future__ import annotations

import json
from pathlib import Path
import re
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGINS_DIR = REPO_ROOT / "plugins"
SCHEMAS_DIR = REPO_ROOT / "schemas"

LEGACY_PLUGINS = (
    "browser-host",
    "ios-simulator",
    "local-llm",
    "local-network",
)
REQUIRED_LOCALES = ("zh-CN", "en-US")
LOCAL_PATH_PATTERNS = (
    re.compile(r"/Us" + r"ers/[A-Za-z0-9._-]+"),
    re.compile(r"C:\\Us" + r"ers\\[A-Za-z0-9._-]+"),
)
FORBIDDEN_TOP_LEVEL_FIELDS = frozenset({
    "remote_access",
    "sql_migrations",
    "custom_migrations",
    "private_key",
    "secret_key",
})


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _build_manifest_validator():
    try:
        import jsonschema  # type: ignore
    except ImportError:
        return None
    manifest_schema = _load_json(SCHEMAS_DIR / "plugin-manifest-v2.schema.json")
    cap_schema = _load_json(SCHEMAS_DIR / "capability-descriptor.schema.json")
    try:
        from referencing import Registry, Resource  # type: ignore

        registry = Registry().with_resources(
            [
                (manifest_schema["$id"], Resource.from_contents(manifest_schema)),
                (cap_schema["$id"], Resource.from_contents(cap_schema)),
            ]
        )
        return jsonschema.Draft202012Validator(manifest_schema, registry=registry)
    except ImportError:
        store = {cap_schema["$id"]: cap_schema}
        resolver = jsonschema.RefResolver.from_schema(manifest_schema, store=store)
        return jsonschema.Draft202012Validator(manifest_schema, resolver=resolver)


class LegacyOfficialPluginsConsistencyTest(unittest.TestCase):
    def test_registry_matches_release_metadata_and_root_indexes(self) -> None:
        registry = _load_json(REPO_ROOT / "registry.json")
        reg_by_id = {entry["plugin_id"]: entry for entry in registry["plugins"]}
        self.assertEqual(sorted(reg_by_id), list(LEGACY_PLUGINS))

        root_readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        plugins_readme = (REPO_ROOT / "plugins" / "README.md").read_text(encoding="utf-8")

        for plugin_id in LEGACY_PLUGINS:
            with self.subTest(plugin_id=plugin_id):
                plugin_dir = PLUGINS_DIR / plugin_id
                release_meta = _load_json(plugin_dir / "release-metadata.json")
                self.assertEqual(reg_by_id[plugin_id]["versions"], release_meta["versions"])
                self.assertIn(plugin_id, root_readme)
                self.assertIn(plugin_id, plugins_readme)

    def test_manifests_locales_readme_and_security_boundaries(self) -> None:
        validator = _build_manifest_validator()
        for plugin_id in LEGACY_PLUGINS:
            with self.subTest(plugin_id=plugin_id):
                plugin_dir = PLUGINS_DIR / plugin_id
                manifest = _load_json(plugin_dir / "soiadeck-plugin.json")
                readme = (plugin_dir / "README.md").read_text(encoding="utf-8")

                self.assertEqual(manifest["schema"], "soiadeck.plugin-manifest/v2")
                self.assertEqual(manifest["plugin_id"], plugin_id)
                self.assertEqual(manifest["runtime"], "subprocess")
                for forbidden in FORBIDDEN_TOP_LEVEL_FIELDS:
                    self.assertNotIn(forbidden, manifest)
                self.assertLessEqual(manifest["memory_limit_mb"], 512)
                self.assertFalse((manifest.get("storage") or {}).get("databases"))
                for iface in manifest.get("interfaces", []):
                    self.assertNotEqual(iface.get("remote_access"), True)
                    self.assertEqual(iface.get("ingress", "local"), "local")

                expected_locales = ("zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE")
                self.assertEqual(manifest["locales"]["supported_locales"], list(expected_locales))
                for locale in expected_locales:
                    locale_doc = _load_json(plugin_dir / "locales" / f"{locale}.json")
                    title = locale_doc.get(manifest["display_name_key"])
                    self.assertIsInstance(title, str)
                    self.assertTrue(str(title).strip())
                    if locale in manifest["display_name"]:
                        self.assertEqual(title, manifest["display_name"][locale])
                    desc = locale_doc.get(manifest["description_key"])
                    self.assertIsInstance(desc, str)
                    self.assertTrue(str(desc).strip())

                for token in (
                    plugin_id,
                    manifest["version"],
                    manifest["category"],
                    manifest["runtime"],
                    manifest["host_api"],
                    manifest["display_name_key"],
                    manifest["description_key"],
                ):
                    self.assertIn(token, readme)

                for pattern in LOCAL_PATH_PATTERNS:
                    self.assertIsNone(pattern.search(readme))

                if validator is not None:
                    errors = [exc.message for exc in validator.iter_errors(manifest)]
                    self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
