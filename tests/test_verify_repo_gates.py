"""Unit tests for verify_repo AST scope, revocations expiry, and cleanup invariants."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import verify_repo  # noqa: E402


class VerifyRepoGatesTest(unittest.TestCase):
    def test_ast_scan_covers_all_plugin_python_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            plugins_dir = root / "plugins"
            (plugins_dir / "demo" / "backend").mkdir(parents=True)
            (plugins_dir / "demo" / "nested" / "tests").mkdir(parents=True)
            (plugins_dir / "demo" / "tests").mkdir(parents=True)
            (plugins_dir / "demo" / "node_modules" / "pkg").mkdir(parents=True)

            (plugins_dir / "top_level.py").write_text("import requests\n", encoding="utf-8")
            (plugins_dir / "demo" / "ipc_worker.py").write_text("import os\nos.system('id')\n", encoding="utf-8")
            (plugins_dir / "demo" / "backend" / "ok.py").write_text("import json\n", encoding="utf-8")
            (plugins_dir / "demo" / "nested" / "tests" / "sneaky.py").write_text(
                "import httpx\n",
                encoding="utf-8",
            )
            (plugins_dir / "demo" / "tests" / "test_valid.py").write_text(
                "from backend import ok\n",
                encoding="utf-8",
            )
            (plugins_dir / "demo" / "tests" / "test_unsafe.py").write_text(
                "import subprocess\nfrom nacl import signing\nsubprocess.run('id', shell=True)\n",
                encoding="utf-8",
            )
            (plugins_dir / "demo" / "node_modules" / "pkg" / "skip.py").write_text(
                "exec('1')\n",
                encoding="utf-8",
            )

            errors: list[str] = []
            verify_repo._check_plugin_python_files(root, plugins_dir, errors)

            self.assertTrue(any("plugins/top_level.py" in e and "requests" in e for e in errors))
            self.assertTrue(any("plugins/demo/ipc_worker.py" in e and "os.system" in e for e in errors))
            self.assertTrue(any("plugins/demo/nested/tests/sneaky.py" in e and "httpx" in e for e in errors))
            self.assertTrue(any("plugins/demo/tests/test_unsafe.py" in e and "nacl" in e for e in errors))
            self.assertTrue(any("plugins/demo/tests/test_unsafe.py" in e and "shell=True" in e for e in errors))
            self.assertFalse(any("plugins/demo/backend/ok.py" in e for e in errors))
            self.assertFalse(any("plugins/demo/tests/test_valid.py" in e for e in errors))
            self.assertFalse(any("node_modules" in e for e in errors))

    def test_revocations_expiry_boundaries(self) -> None:
        now = datetime(2026, 12, 29, 0, 0, 0, tzinfo=timezone.utc)
        cases = (
            ({"expires_at": "2027-01-28T00:00:01Z"}, True),
            ({"expires_at": "2027-01-28T00:00:00Z"}, False),
            ({"expires_at": "2026-12-29T00:00:00Z"}, False),
            ({"expires_at": "2027-06-07T00:00:00"}, False),
            ({"expires_at": ""}, False),
            ({}, False),
        )
        for doc, expected_ok in cases:
            with self.subTest(doc=doc):
                errors: list[str] = []
                verify_repo._check_revocations_expiry(doc, errors, now=now)
                self.assertEqual(len(errors) == 0, expected_ok, f"Unexpected errors: {errors}")

    def test_repo_cleanup_and_schema_invariants(self) -> None:
        self.assertEqual(list((REPO_ROOT / "plugins").rglob("ipc_worker.py")), [])
        self.assertFalse((REPO_ROOT / "schemas" / "signed-inventory.schema.json").exists())

        for manifest_path in sorted((REPO_ROOT / "plugins").glob("*/soiadeck-plugin.json")):
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            for contrib in manifest.get("contributions", []):
                if isinstance(contrib, dict):
                    self.assertNotIn("probe_handler", contrib, str(manifest_path))
                    self.assertNotIn("extensions", contrib, str(manifest_path))

        schema_errors: list[str] = []
        verify_repo._check_schemas(REPO_ROOT, schema_errors)
        self.assertEqual(schema_errors, [])

        manifest_schema = json.loads(
            (REPO_ROOT / "schemas" / "plugin-manifest-v2.schema.json").read_text(encoding="utf-8")
        )
        defs = manifest_schema["$defs"]
        locales_props = defs["locales"]["properties"]
        expected_locales = ["zh-CN", "en-US", "zh-TW", "ja-JP", "de-DE"]
        self.assertEqual(locales_props["default_locale"]["enum"], expected_locales)
        self.assertEqual(locales_props["supported_locales"]["maxItems"], 5)
        self.assertEqual(locales_props["supported_locales"]["items"]["enum"], expected_locales)
        for locale in expected_locales:
            self.assertEqual(locales_props["resources"]["properties"][locale], {"const": f"locales/{locale}.json"})

        contrib_props = defs["acp_agent_adapter"]["properties"]
        for key in ("cli_binary", "min_cli_version", "verified_cli_versions"):
            self.assertIn(key, contrib_props)


if __name__ == "__main__":
    unittest.main()
