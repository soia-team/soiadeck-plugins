"""Read-only consistency and hygiene checks for the 13 four-segment official plugins."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGINS_DIR = REPO_ROOT / "plugins"
SCHEMAS_DIR = REPO_ROOT / "schemas"

FOUR_SEGMENT_PATTERN = re.compile(
    r"^[a-z][a-z0-9]*-[a-z][a-z0-9]*-[a-z][a-z0-9]*-[a-z][a-z0-9]*$"
)
LEGACY_ALLOWLIST = frozenset({
    "browser-host",
    "ios-simulator",
    "local-llm",
    "local-network",
})
EXPECTED_FOUR_SEGMENT_PLUGINS = (
    "soiadeck-acp-copilot-agent",
    "soiadeck-acp-cursor-agent",
    "soiadeck-acp-gemini-agent",
    "soiadeck-acp-grok-agent",
    "soiadeck-acp-hermes-agent",
    "soiadeck-acp-kimi-agent",
    "soiadeck-acp-opencode-agent",
    "soiadeck-acp-qoder-agent",
    "soiadeck-acp-qwen-agent",
    "soiadeck-acp-si-agent",
    "soiadeck-notify-webhook-plugin",
    "soiadeck-ops-otlp-plugin",
    "soiadeck-theme-official-pack",
)
DEPRECATED_LEGACY_IDS = (
    "agent-copilot",
    "agent-cursor",
    "agent-gemini",
    "agent-grok",
    "agent-hermes",
    "agent-kimi",
    "agent-opencode",
    "agent-qoder",
    "agent-qwen",
    "agent-si",
    "theme-pack-official",
    "webhook-notify",
    "webhook-notifier",
    "otlp-exporter",
    "otel-exporter",
)
LOCAL_PATH_PATTERNS = (
    re.compile(r"/Us" + r"ers/[A-Za-z0-9._-]+"),
    re.compile(r"C:\\Us" + r"ers\\[A-Za-z0-9._-]+"),
)
PLACEHOLDER_PATTERN = re.compile(
    r"\b(?:TODO|TBD|FIXME|XXX|PLACEHOLDER|Lorem\s+ipsum)\b",
    re.IGNORECASE,
)
ALLOWED_CATEGORIES = frozenset({"agents", "tools", "notify", "themes", "other"})
REQUIRED_LOCALES = ("zh-CN", "en-US")
MAX_DISPLAY_NAME_LEN = 120
MAX_SUMMARY_LEN = 240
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


class FourSegmentPluginsConsistencyTest(unittest.TestCase):
    def test_exact_13_four_segment_plugins_present(self) -> None:
        non_legacy = sorted(
            child.name
            for child in PLUGINS_DIR.iterdir()
            if child.is_dir() and child.name not in LEGACY_ALLOWLIST
        )
        self.assertEqual(non_legacy, list(EXPECTED_FOUR_SEGMENT_PLUGINS))
        for plugin_id in non_legacy:
            self.assertRegex(plugin_id, FOUR_SEGMENT_PATTERN)

    def test_required_files_and_bilingual_manifest_metadata(self) -> None:
        for plugin_id in EXPECTED_FOUR_SEGMENT_PLUGINS:
            with self.subTest(plugin_id=plugin_id):
                plugin_dir = PLUGINS_DIR / plugin_id
                manifest_path = plugin_dir / "soiadeck-plugin.json"
                readme_path = plugin_dir / "README.md"
                release_meta_path = plugin_dir / "release-metadata.json"

                self.assertTrue(manifest_path.is_file(), f"Missing {manifest_path}")
                self.assertTrue(readme_path.is_file(), f"Missing {readme_path}")
                self.assertTrue(release_meta_path.is_file(), f"Missing {release_meta_path}")

                manifest = _load_json(manifest_path)
                self.assertEqual(manifest.get("schema"), "soiadeck.plugin-manifest/v2")
                self.assertEqual(manifest.get("plugin_id"), plugin_id)
                self.assertIn(manifest.get("category"), ALLOWED_CATEGORIES)
                self.assertIn(manifest.get("runtime"), {"none", "subprocess"})

                display_name = manifest.get("display_name")
                summary = manifest.get("summary")
                self.assertIsInstance(display_name, dict)
                self.assertIsInstance(summary, dict)

                for locale in ("zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE"):
                    locale_path = plugin_dir / "locales" / f"{locale}.json"
                    self.assertTrue(locale_path.is_file(), f"Missing {locale_path}")
                    locale_doc = _load_json(locale_path)

                    name_text = display_name.get(locale)
                    summary_text = summary.get(locale)
                    self.assertIsInstance(name_text, str)
                    self.assertIsInstance(summary_text, str)
                    assert isinstance(name_text, str) and isinstance(summary_text, str)
                    self.assertTrue(name_text.strip())
                    self.assertTrue(summary_text.strip())
                    self.assertLessEqual(len(name_text), MAX_DISPLAY_NAME_LEN)
                    self.assertLessEqual(len(summary_text), MAX_SUMMARY_LEN)

                    for text in (name_text, summary_text):
                        self.assertIsNone(PLACEHOLDER_PATTERN.search(text), f"Placeholder in {plugin_id} {locale}")
                        for pattern in LOCAL_PATH_PATTERNS:
                            self.assertIsNone(pattern.search(text), f"Local path in {plugin_id} {locale}")

                    title_key = manifest["display_name_key"]
                    desc_key = manifest["description_key"]
                    self.assertEqual(locale_doc.get(title_key), name_text)
                    self.assertIsInstance(locale_doc.get(desc_key), str)
                    self.assertTrue(str(locale_doc.get(desc_key)).strip())
                self.assertEqual(
                    manifest["locales"]["supported_locales"],
                    ["zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE"],
                )

    def test_readme_aligns_with_manifest_and_is_hygienic(self) -> None:
        for plugin_id in EXPECTED_FOUR_SEGMENT_PLUGINS:
            with self.subTest(plugin_id=plugin_id):
                plugin_dir = PLUGINS_DIR / plugin_id
                manifest = _load_json(plugin_dir / "soiadeck-plugin.json")
                readme = (plugin_dir / "README.md").read_text(encoding="utf-8")

                self.assertIn(plugin_id, readme)
                self.assertIn(manifest["version"], readme)
                self.assertIn(manifest["category"], readme)
                self.assertIn(manifest["runtime"], readme)
                self.assertIn(manifest["host_api"], readme)
                self.assertIn(manifest["display_name_key"], readme)
                self.assertIn(manifest["description_key"], readme)

                for locale in REQUIRED_LOCALES:
                    self.assertIn(manifest["display_name"][locale], readme)
                    self.assertIn(manifest["summary"][locale], readme)

                for contrib in manifest.get("contributions", []):
                    self.assertIn(contrib["contribution_id"], readme)
                    self.assertIn(contrib["contribution_type"], readme)

                for iface in manifest.get("interfaces", []):
                    self.assertIn(iface["path"], readme)
                    self.assertIn(iface["method"], readme)

                for cap in manifest.get("provides", []):
                    self.assertIn(cap["capability_id"], readme)

                for cap in manifest.get("required_platform_capabilities", []):
                    self.assertIn(cap["capability_id"], readme)

                for pattern in LOCAL_PATH_PATTERNS:
                    self.assertIsNone(pattern.search(readme), f"Local path leaked in {plugin_id}/README.md")

                for legacy_id in DEPRECATED_LEGACY_IDS:
                    legacy_pattern = re.compile(rf"(?<![a-zA-Z0-9_-]){re.escape(legacy_id)}(?![a-zA-Z0-9_-])")
                    self.assertIsNone(
                        legacy_pattern.search(readme),
                        f"Deprecated legacy ID {legacy_id!r} found in {plugin_id}/README.md",
                    )

    def test_manifests_pass_schema_and_security_boundaries(self) -> None:
        validator = _build_manifest_validator()
        for plugin_id in EXPECTED_FOUR_SEGMENT_PLUGINS:
            with self.subTest(plugin_id=plugin_id):
                plugin_dir = PLUGINS_DIR / plugin_id
                manifest = _load_json(plugin_dir / "soiadeck-plugin.json")

                for forbidden in FORBIDDEN_TOP_LEVEL_FIELDS:
                    self.assertNotIn(forbidden, manifest)

                mem_limit = manifest.get("memory_limit_mb")
                if mem_limit is not None:
                    self.assertIsInstance(mem_limit, int)
                    self.assertGreaterEqual(mem_limit, 1)
                    self.assertLessEqual(mem_limit, 512)

                storage = manifest.get("storage") or {}
                self.assertFalse(storage.get("databases"))

                for iface in manifest.get("interfaces", []):
                    self.assertNotEqual(iface.get("remote_access"), True)
                    self.assertEqual(iface.get("ingress", "local"), "local")

                for contrib in manifest.get("contributions", []):
                    manifest_rel = contrib.get("manifest_path")
                    expected_sha = contrib.get("manifest_sha256")
                    if manifest_rel and expected_sha:
                        target = plugin_dir / manifest_rel
                        self.assertTrue(target.is_file(), f"Missing {target}")
                        actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                        self.assertEqual(actual_sha, expected_sha)

                if validator is not None:
                    errors = [exc.message for exc in validator.iter_errors(manifest)]
                    self.assertEqual(errors, [], f"Schema errors for {plugin_id}: {errors}")

    def test_root_and_plugins_readme_index_all_13(self) -> None:
        for rel in ("README.md", "plugins/README.md"):
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            for plugin_id in EXPECTED_FOUR_SEGMENT_PLUGINS:
                self.assertIn(plugin_id, text, f"{plugin_id} missing from {rel}")


if __name__ == "__main__":
    unittest.main()
