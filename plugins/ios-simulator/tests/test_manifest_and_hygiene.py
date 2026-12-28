"""Manifest contract, AST stdlib gate, and hygiene tests for ios-simulator."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PLUGIN_ROOT.parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend.image_utils import sanitized_subprocess_env
from backend.simctl_driver import parse_os_version, validate_bundle_id, validate_log_query, validate_open_url
from backend.errors import SimulatorError


def _load_verify_repo():
    spec = importlib.util.spec_from_file_location("verify_repo", TOOLS_DIR / "verify_repo.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestManifestAndHygiene(unittest.TestCase):
    def test_manifest_fields_and_interfaces(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        schema = json.loads((REPO_ROOT / "schemas" / "plugin-manifest-v2.schema.json").read_text(encoding="utf-8"))
        verify_repo = _load_verify_repo()

        self.assertEqual(manifest["schema"], "soiadeck.plugin-manifest/v2")
        self.assertEqual(manifest["plugin_id"], "ios-simulator")
        self.assertEqual(manifest["kind"], "product")
        self.assertEqual(manifest["version"], "0.1.1")
        self.assertEqual(manifest["api_version"], "soiadeck.plugin/v2")
        self.assertEqual(manifest["host_api"], ">=0.20.0 <1.0.0")
        self.assertEqual(manifest["web_protocol"], 1)
        self.assertEqual(manifest["trust_tier"], "verified-market")
        self.assertEqual(manifest["runtime"], "subprocess")
        self.assertLessEqual(manifest["memory_limit_mb"], 512)
        self.assertEqual(manifest["entrypoints"], {"backend": "backend/main.py", "web": "web/dist/index.js"})

        missing = sorted(verify_repo.REQUIRED_MANIFEST_FIELDS - set(manifest))
        self.assertEqual(missing, [])
        extra = set(manifest) - set(schema["properties"])
        self.assertEqual(extra, set())

        cap_pat = re.compile(schema["$defs"]["interface_declaration"]["properties"]["required_capabilities"]["items"]["pattern"])
        err_pat = re.compile(schema["$defs"]["interface_declaration"]["properties"]["stable_errors"]["items"]["pattern"])
        route_pat = re.compile(schema["$defs"]["interface_declaration"]["properties"]["route_id"]["pattern"])
        path_pat = re.compile(schema["$defs"]["interface_declaration"]["properties"]["path"]["pattern"])
        allowed_iface_keys = set(schema["$defs"]["interface_declaration"]["properties"])
        req_iface_keys = set(schema["$defs"]["interface_declaration"]["required"])

        for idx, iface in enumerate(manifest["interfaces"]):
            self.assertTrue(req_iface_keys.issubset(iface), f"iface[{idx}] missing keys")
            self.assertEqual(set(iface) - allowed_iface_keys, set(), f"iface[{idx}] unknown keys")
            self.assertEqual(iface.get("ingress"), "local")
            self.assertIsNot(iface.get("remote_access"), True)
            self.assertRegex(iface["route_id"], route_pat)
            self.assertRegex(iface["path"], path_pat)
            for cap in iface["required_capabilities"]:
                self.assertRegex(cap, cap_pat)
            for err in iface["stable_errors"]:
                self.assertRegex(err, err_pat)
            if iface["operation_class"] in ("command", "host_action"):
                self.assertEqual(iface.get("idempotency"), "not_applicable")
            if iface["operation_class"] == "stream":
                self.assertTrue(iface.get("may_stream"))

    def test_backend_ast_pure_stdlib_and_hygiene(self) -> None:
        verify_repo = _load_verify_repo()
        errors: list[str] = []
        for py_file in sorted((PLUGIN_ROOT / "backend").rglob("*.py")):
            verify_repo._check_backend_ast(py_file, py_file.relative_to(REPO_ROOT).as_posix(), errors)
        self.assertEqual(errors, [])

        for path in sorted(PLUGIN_ROOT.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for marker in verify_repo.PRIVATE_KEY_MARKERS:
                self.assertNotIn(marker, text, str(path))
            for pattern in verify_repo.LOCAL_PATH_PATTERNS:
                self.assertIsNone(pattern.search(text), str(path))

    def test_locales_and_release_metadata(self) -> None:
        zh = json.loads((PLUGIN_ROOT / "locales" / "zh-CN.json").read_text(encoding="utf-8"))
        en = json.loads((PLUGIN_ROOT / "locales" / "en-US.json").read_text(encoding="utf-8"))
        self.assertEqual(set(zh), set(en))
        for key in (
            "plugins.ios_simulator.title",
            "plugins.ios_simulator.description",
            "notifications.ios-simulator.takeover-required.title",
            "notifications.ios-simulator.takeover-required.body",
        ):
            self.assertIn(key, zh)
            self.assertTrue(zh[key].strip())
            self.assertTrue(en[key].strip())

        meta = json.loads((PLUGIN_ROOT / "release-metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(len(meta["versions"]), 1)
        self.assertEqual(meta["versions"][0]["version"], "0.1.0")

    def test_web_contract_wording_and_sandbox_bridge(self) -> None:
        i18n_dir = PLUGIN_ROOT / "web" / "src" / "i18n"
        en_msgs = json.loads((i18n_dir / "messages.en-US.json").read_text(encoding="utf-8"))["messages"]
        self.assertEqual(en_msgs["ios-simulator.ctl.agent"], "Agent active")
        for loc in ("zh-CN", "en-US", "ja-JP", "zh-TW", "de-DE"):
            msgs = json.loads((i18n_dir / f"messages.{loc}.json").read_text(encoding="utf-8"))["messages"]
            self.assertEqual(set(msgs), set(en_msgs), loc)
        en_errs = json.loads((i18n_dir / "error-messages.en-US.json").read_text(encoding="utf-8"))["messages"]
        for loc in ("zh-CN", "en-US", "ja-JP", "zh-TW", "de-DE"):
            errs = json.loads((i18n_dir / f"error-messages.{loc}.json").read_text(encoding="utf-8"))["messages"]
            self.assertEqual(set(errs), set(en_errs), loc)

        index_ts = (PLUGIN_ROOT / "web" / "src" / "index.ts").read_text(encoding="utf-8")
        self.assertIn("WorkspacePanel", index_ts)
        self.assertIn("PluginIosSimulatorPanel", index_ts)

        contrib_ts = (PLUGIN_ROOT / "web" / "src" / "contributions.tsx").read_text(encoding="utf-8")
        self.assertIn("export function WorkspacePanel", contrib_ts)
        self.assertIn("props.view.sub", contrib_ts)

        for src_file in sorted((PLUGIN_ROOT / "web" / "src").rglob("*.ts*")):
            text = src_file.read_text(encoding="utf-8")
            self.assertNotIn("window.parent.postMessage", text, str(src_file))

    def test_parse_os_version_and_validators(self) -> None:
        self.assertEqual(parse_os_version("com.apple.CoreSimulator.SimRuntime.iOS-27-3", "iPhone 18 Pro"), "iOS 27.3")
        self.assertEqual(parse_os_version("com.apple.CoreSimulator.SimRuntime.iOS-27-3", "iPad Pro 13-inch (M5)"), "iPadOS 27.3")
        self.assertEqual(validate_log_query(last="45s", limit=50, predicate='subsystem == "com.apple"'), ("45s", 50, 'subsystem == "com.apple"'))
        for bad_last in ("30d", "0s", "99999s", "30s;id"):
            with self.assertRaises(SimulatorError):
                validate_log_query(last=bad_last)
        self.assertEqual(validate_log_query(last="")[0], "30s")
        self.assertEqual(validate_log_query(last=None)[0], "30s")
        for bad_limit in (0, 501, -5, "abc", True):
            with self.assertRaises(SimulatorError):
                validate_log_query(limit=bad_limit)
        with self.assertRaises(SimulatorError):
            validate_log_query(predicate="bad\npredicate")
        self.assertEqual(validate_open_url("https://example.com"), "https://example.com")
        with self.assertRaises(SimulatorError):
            validate_open_url("https://example.com\r\ninjected")
        self.assertEqual(validate_bundle_id("com.apple.Preferences"), "com.apple.Preferences")
        with self.assertRaises(SimulatorError):
            validate_bundle_id("bad;id")

    def test_sanitized_subprocess_env_strips_tokens(self) -> None:
        os.environ["PLUGIN_PROXY_TOKEN"] = "proxy-secret"
        os.environ["SOIADECK_TEST_SECRET"] = "soiadeck-secret"
        try:
            cleaned = sanitized_subprocess_env()
            self.assertNotIn("PLUGIN_PROXY_TOKEN", cleaned)
            self.assertNotIn("SOIADECK_TEST_SECRET", cleaned)
        finally:
            os.environ.pop("PLUGIN_PROXY_TOKEN", None)
            os.environ.pop("SOIADECK_TEST_SECRET", None)


if __name__ == "__main__":
    unittest.main()
