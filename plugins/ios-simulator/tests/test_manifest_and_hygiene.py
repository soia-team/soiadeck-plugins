"""Manifest contract, AST stdlib gate, and hygiene tests for ios-simulator."""

from __future__ import annotations

import copy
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


def _validate_workspace_panel_contribution(contrib: object, schema: dict) -> list[str]:
    """Validate one workspace_panel contribution against schema rules using stdlib only."""
    ws_def = schema["$defs"]["workspace_panel_contribution"]
    payload_schema = ws_def["properties"]["payload"]
    if not isinstance(contrib, dict):
        return ["contribution must be an object"]
    errors: list[str] = []
    req_outer = set(ws_def["required"])
    allowed_outer = set(ws_def["properties"])
    missing = req_outer - set(contrib)
    if missing:
        errors.append(f"missing outer keys: {sorted(missing)}")
    if ws_def.get("additionalProperties") is False:
        extra = set(contrib) - allowed_outer
        if extra:
            errors.append(f"unexpected outer keys: {sorted(extra)}")
    if contrib.get("contribution_type") != "workspace_panel":
        errors.append("contribution_type must be workspace_panel")
    stable_pat = re.compile(schema["$defs"]["stable_id"]["pattern"])
    for key in ("contribution_id", "resource_id"):
        val = contrib.get(key)
        if not isinstance(val, str) or val.endswith("\n") or stable_pat.fullmatch(val) is None:
            errors.append(f"invalid {key}")
    payload = contrib.get("payload")
    if not isinstance(payload, dict):
        errors.append("payload must be an object")
        return errors
    allowed_payload = payload_schema["properties"]
    if payload_schema.get("additionalProperties") is False:
        extra_payload = set(payload) - set(allowed_payload)
        if extra_payload:
            errors.append(f"unexpected payload keys: {sorted(extra_payload)}")
    for key, val in payload.items():
        if key not in allowed_payload:
            continue
        prop = allowed_payload[key]
        if "$ref" in prop:
            ref_name = prop["$ref"].rsplit("/", 1)[-1]
            prop = schema["$defs"][ref_name]
        prop_type = prop.get("type")
        if prop_type == "string":
            if not isinstance(val, str):
                errors.append(f"{key} must be string")
                continue
            if "minLength" in prop and len(val) < prop["minLength"]:
                errors.append(f"{key} shorter than minLength")
            if "maxLength" in prop and len(val) > prop["maxLength"]:
                errors.append(f"{key} longer than maxLength")
            if "pattern" in prop and (val.endswith("\n") or re.fullmatch(prop["pattern"], val) is None):
                errors.append(f"{key} pattern mismatch")
        elif prop_type == "array":
            if not isinstance(val, list):
                errors.append(f"{key} must be array")
                continue
            if "minItems" in prop and len(val) < prop["minItems"]:
                errors.append(f"{key} fewer than minItems")
            if "maxItems" in prop and len(val) > prop["maxItems"]:
                errors.append(f"{key} more than maxItems")
            if prop.get("uniqueItems") and len(val) != len(set(val)):
                errors.append(f"{key} items must be unique")
            enum_vals = prop.get("items", {}).get("enum")
            if enum_vals is not None and any(item not in enum_vals for item in val):
                errors.append(f"{key} contains invalid enum value")
    return errors


def _build_manifest_validator(schema: dict, cap_schema: dict):
    try:
        import jsonschema  # type: ignore
    except ImportError:
        return None
    try:
        from referencing import Registry, Resource  # type: ignore

        reg = Registry().with_resources(
            [
                (schema["$id"], Resource.from_contents(schema)),
                (cap_schema["$id"], Resource.from_contents(cap_schema)),
            ]
        )
        return jsonschema.Draft202012Validator(schema, registry=reg)
    except ImportError:
        store = {cap_schema["$id"]: cap_schema}
        resolver = jsonschema.RefResolver.from_schema(schema, store=store)
        return jsonschema.Draft202012Validator(schema, resolver=resolver)


class TestManifestAndHygiene(unittest.TestCase):
    def test_manifest_fields_and_interfaces(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        schema = json.loads((REPO_ROOT / "schemas" / "plugin-manifest-v2.schema.json").read_text(encoding="utf-8"))
        verify_repo = _load_verify_repo()

        self.assertEqual(manifest["schema"], "soiadeck.plugin-manifest/v2")
        self.assertEqual(manifest["plugin_id"], "ios-simulator")
        self.assertEqual(manifest["kind"], "product")
        self.assertEqual(manifest["version"], "0.1.3")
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
        base = json.loads((PLUGIN_ROOT / "locales" / "zh-CN.json").read_text(encoding="utf-8"))
        expected_keys = (
            "plugins.ios_simulator.title",
            "plugins.ios_simulator.description",
            "notifications.ios-simulator.takeover-required.title",
            "notifications.ios-simulator.takeover-required.body",
        )
        for locale in ("zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE"):
            doc = json.loads((PLUGIN_ROOT / "locales" / f"{locale}.json").read_text(encoding="utf-8"))
            self.assertEqual(set(doc), set(base), locale)
            for key in expected_keys:
                self.assertIn(key, doc, locale)
                self.assertTrue(doc[key].strip(), f"{locale}:{key}")

        meta = json.loads((PLUGIN_ROOT / "release-metadata.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(meta["versions"]), 1)
        released_versions = [entry["version"] for entry in meta["versions"]]
        self.assertIn("0.1.0", released_versions)
        self.assertEqual(len(released_versions), len(set(released_versions)))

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

        use_ios_sim = (PLUGIN_ROOT / "web" / "src" / "pages" / "IosSim" / "use-ios-sim.ts").read_text(encoding="utf-8")
        guard_idx = use_ios_sim.index("if (!delivery.ok) {")
        clear_idx = use_ios_sim.index("setAnnotations([]);", guard_idx)
        self.assertLess(guard_idx, clear_idx)
        self.assertIn("showToast(toastMessages.attachFailed, \"warn\");", use_ios_sim[guard_idx:clear_idx])
        self.assertIn("return;", use_ios_sim[guard_idx:clear_idx])
        # Recording stop must attach dataUrl derived from backend data_b64 for host validation.
        rec_idx = use_ios_sim.index('kind: "recording"')
        rec_window = use_ios_sim[max(0, rec_idx - 260) : rec_idx + 320]
        self.assertIn("result.data_b64", rec_window)
        self.assertIn("dataUrl", rec_window)

    def test_composer_attach_delivery_confirmation_contract(self) -> None:
        import shutil
        import subprocess

        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node is unavailable")
        ts_path = PLUGIN_ROOT / "web" / "src" / "pages" / "IosSim" / "use-ios-sim.ts"
        script = (
            "import assert from 'node:assert/strict';\n"
            "import fs from 'node:fs';\n"
            "import { stripTypeScriptTypes } from 'node:module';\n"
            f"const raw = fs.readFileSync({json.dumps(str(ts_path))}, 'utf8');\n"
            "const start = raw.indexOf('export type PanelBridgeMessage =');\n"
            "const end = raw.indexOf('function emitOpenSession(');\n"
            "const snippet = raw.slice(start, end);\n"
            "const js = stripTypeScriptTypes(snippet);\n"
            "const mod = await import('data:text/javascript;base64,' + Buffer.from(js).toString('base64'));\n"
            "const validPayload = { kind: 'annotation', source: 'ios-simulator', sessionId: 'sess-1', "
            "deviceUdid: 'u1', deviceName: 'iPhone', mimeType: 'image/png', dataUrl: 'data:image/png;base64,AAAA' };\n"
            "const recordingPayload = { kind: 'recording', source: 'ios-simulator', sessionId: 'sess-1', "
            "deviceUdid: 'u1', deviceName: 'iPhone', mimeType: 'video/mp4', dataUrl: 'data:video/mp4;base64,AAAA', durationMs: 1200 };\n"
            "const msg1 = mod.createPanelComposerAttachMessage(validPayload);\n"
            "const msg2 = mod.createPanelComposerAttachMessage(recordingPayload);\n"
            "assert.ok(msg1 && msg2);\n"
            "assert.equal(msg1.t, 'composer.attach');\n"
            "assert.equal(typeof msg1.id, 'number');\n"
            "assert.ok(Number.isSafeInteger(msg1.id) && msg1.id > 0);\n"
            "assert.equal(msg2.t, 'composer.attach');\n"
            "assert.equal(msg2.fileName, 'ios-sim-recording.mp4');\n"
            "assert.equal(msg2.mimeType, 'video/mp4');\n"
            "assert.equal(msg2.dataBase64, 'AAAA');\n"
            "assert.ok(msg2.id > msg1.id);\n"
            "assert.equal(mod.createPanelComposerAttachMessage({ ...recordingPayload, dataUrl: undefined }), null);\n"
            "assert.equal(mod.createPanelComposerAttachMessage({ ...recordingPayload, dataUrl: 'data:image/png;base64,AAAA' }), null);\n"
            "mod.setPanelBridgeSender(null);\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload), { ok: false, reason: 'no_host_bridge' });\n"
            "mod.setPanelBridgeSender(() => undefined);\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload), { ok: false, reason: 'unconfirmed' });\n"
            "mod.setPanelBridgeSender(() => false);\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload), { ok: false, reason: 'rejected' });\n"
            "mod.setPanelBridgeSender(() => { throw new Error('boom'); });\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload), { ok: false, reason: 'send_failed' });\n"
            "mod.setPanelBridgeSender(() => new Promise(() => {}));\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload, undefined, { timeoutMs: 60 }), { ok: false, reason: 'timeout' });\n"
            "mod.setPanelBridgeSender((msg) => ({ t: 'result', id: msg.id, value: { ok: true } }));\n"
            "assert.deepEqual(await mod.deliverComposerAttachment({ ...validPayload, dataUrl: undefined }), { ok: false, reason: 'invalid_payload' });\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload), { ok: true });\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(recordingPayload), { ok: true });\n"
            "mod.setPanelBridgeSender((msg) => ({ t: 'result', id: msg.id + 77, value: { ok: true } }));\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload), { ok: false, reason: 'unconfirmed' });\n"
            "mod.setPanelBridgeSender((msg) => ({ t: 'error', id: msg.id, error: { code: 'permission.capability_denied', message: 'denied', status: 403 } }));\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload), { ok: false, reason: 'rejected' });\n"
            "const ch = new MessageChannel();\n"
            "ch.port1.start();\n"
            "ch.port2.start();\n"
            "ch.port1.addEventListener('message', (ev) => {\n"
            "  const req = JSON.parse(String(ev.data));\n"
            "  assert.equal(req.t, 'composer.attach');\n"
            "  assert.equal(typeof req.id, 'number');\n"
            "  ch.port1.postMessage(JSON.stringify({ t: 'result', id: req.id + 999, value: { ok: true } }));\n"
            "  if (req.fileName === 'ios-sim-recording.mp4') {\n"
            "    ch.port1.postMessage(JSON.stringify({ t: 'result', id: req.id, value: { ok: true } }));\n"
            "  } else {\n"
            "    ch.port1.postMessage(JSON.stringify({ t: 'error', id: req.id, error: { code: 'request.invalid_body', message: 'bad', status: 400 } }));\n"
            "  }\n"
            "});\n"
            "mod.setPanelBridgeSender(mod.createMessagePortPanelBridgeSender(ch.port2, 500));\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(recordingPayload), { ok: true });\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload), { ok: false, reason: 'rejected' });\n"
            "ch.port1.close();\n"
            "ch.port2.close();\n"
            "mod.setPanelBridgeSender(null);\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload, () => true), { ok: true });\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload, () => false), { ok: false, reason: 'rejected' });\n"
            "assert.deepEqual(await mod.deliverComposerAttachment(validPayload, () => undefined), { ok: false, reason: 'unconfirmed' });\n"
            "console.log('ATTACH_CONTRACT_OK');\n"
        )
        done = subprocess.run(
            [node_bin, "--input-type=module", "-e", script],
            capture_output=True,
            text=True,
            check=False,
        )
        if "stripTypeScriptTypes" in done.stderr and "is not a function" in done.stderr:
            self.skipTest("node does not support stripTypeScriptTypes")
        self.assertEqual(done.returncode, 0, msg=done.stderr + done.stdout)
        self.assertIn("ATTACH_CONTRACT_OK", done.stdout)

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
        for bad_url in (
            "https://example.com\r\ninjected",
            "file:///etc/passwd",
            "javascript:alert(1)",
            "http://127.0.0.1:8080/",
            "http://localhost:3000/",
            "http://sub.localhost:3000/",
            "http://[::1]:8080/",
            "http://[::ffff:127.0.0.1]:8080/",
            "http://2130706433:8080/",
            "http://10.0.0.1/",
            "http://192.168.1.1/",
            "https://example.com:21005/",
            "http://example.com:5173/",
        ):
            with self.assertRaises(SimulatorError, msg=f"expected blocked URL: {bad_url}"):
                validate_open_url(bad_url)
        self.assertEqual(validate_bundle_id("com.apple.Preferences"), "com.apple.Preferences")
        with self.assertRaises(SimulatorError):
            validate_bundle_id("bad;id")

    def test_workspace_panel_payload_contract(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        schema = json.loads((REPO_ROOT / "schemas" / "plugin-manifest-v2.schema.json").read_text(encoding="utf-8"))
        cap_schema = json.loads((REPO_ROOT / "schemas" / "capability-descriptor.schema.json").read_text(encoding="utf-8"))

        ws_def = schema["$defs"]["workspace_panel_contribution"]
        self.assertIs(ws_def["additionalProperties"], False)
        payload_schema = ws_def["properties"]["payload"]
        self.assertIs(payload_schema["additionalProperties"], False)
        self.assertEqual(payload_schema["required"], [])
        allowed_keys = {"panel_id", "icon", "shortcut", "label", "label_key", "hint", "platforms"}
        self.assertEqual(set(payload_schema["properties"]), allowed_keys)
        self.assertIn({"$ref": "#/$defs/workspace_panel_contribution"}, schema["$defs"]["contribution"]["anyOf"])

        panels = [c for c in manifest["contributions"] if c.get("contribution_id") == "ios-simulator.panel"]
        self.assertEqual(len(panels), 1)
        panel = panels[0]
        self.assertEqual(panel["contribution_type"], "workspace_panel")
        self.assertEqual(panel["resource_id"], "ios-simulator.panel")
        payload = panel["payload"]
        expected_payload = {
            "panel_id": "ios-simulator.panel",
            "icon": "phone",
            "shortcut": "I",
            "label_key": "plugins.ios_simulator.title",
            "platforms": ["darwin"],
        }
        self.assertEqual(payload, expected_payload)
        self.assertTrue(set(payload).issubset(allowed_keys))

        for loc in ("zh-CN", "en-US"):
            msgs = json.loads((PLUGIN_ROOT / "locales" / f"{loc}.json").read_text(encoding="utf-8"))
            self.assertIn(payload["label_key"], msgs)
            self.assertTrue(msgs[payload["label_key"]].strip())

        self.assertRegex(payload["panel_id"], payload_schema["properties"]["panel_id"]["pattern"])
        self.assertRegex(payload["icon"], payload_schema["properties"]["icon"]["pattern"])
        self.assertRegex(payload["shortcut"], payload_schema["properties"]["shortcut"]["pattern"])
        self.assertRegex(payload["label_key"], schema["$defs"]["message_key"]["pattern"])
        self.assertEqual(len(payload["platforms"]), len(set(payload["platforms"])))
        allowed_platforms = set(payload_schema["properties"]["platforms"]["items"]["enum"])
        self.assertTrue(set(payload["platforms"]).issubset(allowed_platforms))

        self.assertEqual(_validate_workspace_panel_contribution(panel, schema), [])

        validator = _build_manifest_validator(schema, cap_schema)
        if validator is not None:
            self.assertEqual([exc.message for exc in validator.iter_errors(manifest)], [])

        def with_panel(candidate: dict) -> dict:
            cloned = copy.deepcopy(manifest)
            cloned["contributions"] = [
                candidate if c.get("contribution_id") == "ios-simulator.panel" else c
                for c in cloned["contributions"]
            ]
            return cloned

        invalid_contributions = {
            "payload_extra_key": {**panel, "payload": {**payload, "unexpected": True}},
            "payload_extra_url": {**panel, "payload": {**payload, "url": "https://example.invalid"}},
            "outer_extra_key": {**panel, "extra_outer": "nope"},
            "payload_not_object": {**panel, "payload": "bad"},
            "payload_null": {**panel, "payload": None},
            "invalid_panel_id": {**panel, "payload": {**payload, "panel_id": "single"}},
            "invalid_shortcut": {**panel, "payload": {**payload, "shortcut": "i"}},
            "invalid_platform": {**panel, "payload": {**payload, "platforms": ["freebsd"]}},
            "duplicate_platforms": {**panel, "payload": {**payload, "platforms": ["darwin", "darwin"]}},
            "invalid_label_key": {**panel, "payload": {**payload, "label_key": "InvalidKey"}},
            "multiline_label": {**panel, "payload": {**payload, "label": "line1\nline2"}},
            "multiline_hint": {**panel, "payload": {**payload, "hint": "line1\nline2"}},
        }
        for name, candidate in invalid_contributions.items():
            with self.subTest(case=name):
                self.assertTrue(
                    _validate_workspace_panel_contribution(candidate, schema),
                    f"Expected stdlib schema check to reject {name}",
                )
                if validator is not None:
                    errs = list(validator.iter_errors(with_panel(candidate)))
                    self.assertTrue(errs, f"Expected jsonschema validator to reject {name}")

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
