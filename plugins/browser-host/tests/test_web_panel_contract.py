"""Contract tests for browser-host web panel manifest, i18n, build info, and attach ack."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = PLUGIN_ROOT.parents[1]
WEB_ROOT = PLUGIN_ROOT / "web"
I18N_ROOT = WEB_ROOT / "src" / "i18n"
BRIDGE_TS = WEB_ROOT / "src" / "pages" / "BrowserHost" / "bridge.ts"
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_ui_ratchet  # noqa: E402
import web_bundle  # noqa: E402

LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE")
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z0-9_]+)\}")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _load_verify_repo():
    spec = importlib.util.spec_from_file_location("verify_repo", TOOLS_DIR / "verify_repo.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _placeholders(text: str) -> set[str]:
    return set(PLACEHOLDER_RE.findall(text))


class BrowserHostWebPanelContractTests(unittest.TestCase):
    def test_manifest_and_web_package_invariants(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["plugin_id"], "browser-host")
        self.assertEqual(manifest["entrypoints"]["web"], web_bundle.WEB_ENTRY)
        self.assertEqual(manifest["entrypoints"]["backend"], "backend/main.py")
        self.assertIsInstance(manifest.get("web_protocol"), int)
        self.assertGreaterEqual(manifest["web_protocol"], 1)
        self.assertLessEqual(int(manifest["memory_limit_mb"]), 512)

        verify_repo = _load_verify_repo()
        errors: list[str] = []
        verify_repo._check_web(REPO_ROOT, PLUGIN_ROOT, manifest, errors)
        self.assertEqual(errors, [], f"Web manifest errors: {errors}")

        self.assertTrue(
            any(
                isinstance(c, dict) and c.get("contribution_type") == "workspace_panel"
                for c in manifest.get("contributions", [])
            )
        )
        for iface in manifest.get("interfaces", []):
            self.assertEqual(iface.get("ingress", "local"), "local")
            self.assertIsNot(iface.get("remote_access"), True)

        pkg = json.loads((WEB_ROOT / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg["exports"]["."], "./src/index.ts")
        self.assertTrue((WEB_ROOT / "tsconfig.json").is_file())
        self.assertTrue((WEB_ROOT / "src" / "index.ts").is_file())

    def test_ui_ratchet_is_zero_debt(self) -> None:
        counts = check_ui_ratchet.measure_plugin_web(WEB_ROOT / "src")
        self.assertEqual(
            counts,
            {"raw_controls": 0, "inline_styles": 0, "hex_colors": 0},
            f"Expected zero UI ratchet debt for browser-host, got {counts}",
        )

    def test_five_locale_message_and_error_catalogs_are_complete(self) -> None:
        for stem in ("messages", "error-messages"):
            meta_path = I18N_ROOT / f"{stem}.meta.json"
            self.assertTrue(meta_path.is_file(), f"Missing {meta_path}")
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            self.assertEqual(meta.get("schema_version"), 1)
            self.assertEqual(meta.get("namespace"), "browser-host")

            ref_messages: dict[str, str] | None = None
            ref_placeholders: dict[str, set[str]] | None = None
            for locale in LOCALES:
                path = I18N_ROOT / f"{stem}.{locale}.json"
                self.assertTrue(path.is_file(), f"Missing {path}")
                doc = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(doc.get("schema_version"), 1)
                self.assertEqual(doc.get("namespace"), "browser-host")
                self.assertEqual(doc.get("locale"), locale)
                msgs = doc.get("messages")
                self.assertIsInstance(msgs, dict)
                self.assertGreater(len(msgs), 0, f"{path.name} messages must be non-empty")
                for key, val in msgs.items():
                    self.assertTrue(key.startswith("browser-host."), f"Bad key prefix: {key}")
                    self.assertIsInstance(val, str)
                    self.assertTrue(val.strip(), f"Empty translation for {key} in {locale}")
                cur_ph = {k: _placeholders(v) for k, v in msgs.items()}
                if ref_messages is None:
                    ref_messages = msgs
                    ref_placeholders = cur_ph
                else:
                    self.assertEqual(set(msgs), set(ref_messages), f"Key mismatch in {path.name}")
                    self.assertEqual(cur_ph, ref_placeholders, f"Placeholder mismatch in {path.name}")

            assert ref_placeholders is not None
            meta_args = meta.get("args")
            self.assertIsInstance(meta_args, dict)
            expected_args = {k: sorted(v) for k, v in ref_placeholders.items() if v}
            self.assertEqual(meta_args, expected_args, f"args mismatch in {meta_path.name}")

    def test_host_sdk_lock_and_released_build_info_match_sources(self) -> None:
        lock = web_bundle.read_lock_doc(PLUGIN_ROOT)
        self.assertEqual(lock["schema"], web_bundle.LOCK_SCHEMA)
        self.assertIn("sdk_digest", lock)

        info_path = WEB_ROOT / web_bundle.RELEASED_BUILD_INFO
        self.assertTrue(info_path.is_file(), f"Missing {info_path}")
        info = json.loads(info_path.read_text(encoding="utf-8"))
        self.assertEqual(info.get("source_digest"), web_bundle.source_digest(PLUGIN_ROOT))
        self.assertEqual(info.get("host_commit"), lock["host_commit"])
        self.assertEqual(info.get("sdk_digest"), lock["sdk_digest"])

        files = info.get("files")
        self.assertIsInstance(files, dict)
        self.assertEqual(set(files), set(web_bundle.WEB_DIST_FILES))
        for name, digest in files.items():
            self.assertRegex(str(digest), SHA256_HEX_RE, f"Invalid sha256 for {name}")

        digests = web_bundle.released_dist_digests(PLUGIN_ROOT)
        self.assertIn(f"web/dist/{web_bundle.BUILD_INFO}", digests)

    def test_composer_attach_requires_explicit_host_ack(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node runtime is required to execute bridge.ts contract test")

        self.assertTrue(BRIDGE_TS.is_file(), f"Missing {BRIDGE_TS}")
        harness = r"""
import assert from "node:assert/strict";
import fs from "node:fs";
import module from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";

const bridgePath = process.argv[2];
const tmpDir = path.dirname(process.argv[1]);
const source = fs.readFileSync(bridgePath, "utf8");
const js = module.stripTypeScriptTypes(source);
const jsPath = path.join(tmpDir, "bridge.mjs");
fs.writeFileSync(jsPath, js, "utf8");
const bridge = await import(pathToFileURL(jsPath).href);

const validPayload = {
  kind: "screenshot",
  source: "browser-host",
  sessionId: "sess-01.ok",
  mimeType: "image/png",
  dataUrl: "data:image/png;base64,iVBORw0KGgo=",
  note: "hello\u0000world",
};

// No bridge and no callback must fail closed.
bridge.setPanelBridgeSender(null);
assert.deepEqual(await bridge.deliverComposerAttachment(validPayload), {
  ok: false,
  reason: "no_host_bridge",
});

// Invalid payloads must fail closed before calling sender.
assert.equal(bridge.createPanelComposerAttachMessage({ ...validPayload, sessionId: "../escape" }), null);
assert.equal(bridge.createPanelComposerAttachMessage({ ...validPayload, mimeType: "image/svg+xml" }), null);
assert.equal(
  bridge.createPanelComposerAttachMessage({
    ...validPayload,
    mimeType: "image/jpeg",
    dataUrl: "data:image/png;base64,iVBORw0KGgo=",
  }),
  null,
);
assert.equal(
  bridge.createPanelComposerAttachMessage({ ...validPayload, dataUrl: "data:image/png;base64,!!!" }),
  null,
);

const sanitized = bridge.createPanelComposerAttachMessage(validPayload);
const sanitized2 = bridge.createPanelComposerAttachMessage(validPayload);
assert.ok(sanitized && sanitized2);
assert.equal(sanitized.t, "composer.attach");
assert.equal(typeof sanitized.id, "number");
assert.ok(Number.isSafeInteger(sanitized.id) && sanitized.id > 0);
assert.ok(sanitized2.id > sanitized.id);
assert.equal(sanitized.text, "helloworld");
assert.equal(sanitized.fileName, "browser-host-screenshot.png");

// Callback-only confirmation rules.
assert.deepEqual(
  await bridge.deliverComposerAttachment(validPayload, () => undefined, { timeoutMs: 80 }),
  { ok: false, reason: "unconfirmed" },
);
assert.deepEqual(
  await bridge.deliverComposerAttachment(validPayload, () => false, { timeoutMs: 80 }),
  { ok: false, reason: "rejected" },
);
assert.deepEqual(
  await bridge.deliverComposerAttachment(
    validPayload,
    () => {
      throw new Error("boom");
    },
    { timeoutMs: 80 },
  ),
  { ok: false, reason: "send_failed" },
);
assert.deepEqual(
  await bridge.deliverComposerAttachment(
    validPayload,
    () => new Promise(() => {}),
    { timeoutMs: 60 },
  ),
  { ok: false, reason: "timeout" },
);
assert.deepEqual(
  await bridge.deliverComposerAttachment(validPayload, async () => true, { timeoutMs: 80 }),
  { ok: true },
);

// Host bridge sender confirmation rules (including numeric-ID PluginFrame wire replies).
let seen = [];
bridge.setPanelBridgeSender((msg) => {
  seen.push(msg);
});
assert.deepEqual(await bridge.deliverComposerAttachment(validPayload, undefined, { timeoutMs: 80 }), {
  ok: false,
  reason: "unconfirmed",
});
assert.equal(seen.length, 1);
assert.equal(seen[0].t, "composer.attach");
assert.equal(typeof seen[0].id, "number");

bridge.setPanelBridgeSender((msg) => ({ t: "result", id: msg.id, value: { ok: true } }));
assert.deepEqual(await bridge.deliverComposerAttachment(validPayload, undefined, { timeoutMs: 80 }), {
  ok: true,
});

bridge.setPanelBridgeSender((msg) => ({ t: "result", id: msg.id + 42, value: { ok: true } }));
assert.deepEqual(await bridge.deliverComposerAttachment(validPayload, undefined, { timeoutMs: 80 }), {
  ok: false,
  reason: "unconfirmed",
});

bridge.setPanelBridgeSender((msg) => ({
  t: "error",
  id: msg.id,
  error: { code: "permission.capability_denied", message: "denied", status: 403 },
}));
assert.deepEqual(await bridge.deliverComposerAttachment(validPayload, undefined, { timeoutMs: 80 }), {
  ok: false,
  reason: "rejected",
});

// End-to-end MessageChannel wire roundtrip matching PluginFrame numeric ID replies.
const channel = new MessageChannel();
channel.port1.start();
channel.port2.start();
channel.port1.addEventListener("message", (event) => {
  const req = JSON.parse(String(event.data));
  assert.equal(req.t, "composer.attach");
  assert.equal(typeof req.id, "number");
  // Emit a mismatched-ID reply first; sender must ignore it and wait for the exact ID.
  channel.port1.postMessage(JSON.stringify({ t: "result", id: req.id + 100, value: { ok: true } }));
  if (req.text === "deny-me") {
    channel.port1.postMessage(
      JSON.stringify({
        t: "error",
        id: req.id,
        error: { code: "permission.capability_denied", message: "slot denied", status: 403 },
      }),
    );
  } else {
    channel.port1.postMessage(JSON.stringify({ t: "result", id: req.id, value: { ok: true } }));
  }
});
bridge.setPanelBridgeSender(bridge.createMessagePortPanelBridgeSender(channel.port2, 500));
assert.deepEqual(await bridge.deliverComposerAttachment(validPayload), { ok: true });
assert.deepEqual(await bridge.deliverComposerAttachment({ ...validPayload, note: "deny-me" }), {
  ok: false,
  reason: "rejected",
});
channel.port1.close();
channel.port2.close();

bridge.setPanelBridgeSender(() => false);
assert.deepEqual(await bridge.deliverComposerAttachment(validPayload, undefined, { timeoutMs: 80 }), {
  ok: false,
  reason: "rejected",
});

bridge.setPanelBridgeSender(() => {
  throw new Error("bridge down");
});
assert.deepEqual(await bridge.deliverComposerAttachment(validPayload, undefined, { timeoutMs: 80 }), {
  ok: false,
  reason: "send_failed",
});

bridge.setPanelBridgeSender(() => new Promise(() => {}));
assert.deepEqual(await bridge.deliverComposerAttachment(validPayload, undefined, { timeoutMs: 60 }), {
  ok: false,
  reason: "timeout",
});

let senderCalls = 0;
bridge.setPanelBridgeSender(async (msg) => {
  senderCalls += 1;
  return { t: "result", id: msg.id, value: { ok: true } };
});
assert.deepEqual(
  await bridge.deliverComposerAttachment(validPayload, () => false, { timeoutMs: 80 }),
  { ok: false, reason: "rejected" },
);
assert.equal(senderCalls, 0);

assert.deepEqual(
  await bridge.deliverComposerAttachment(validPayload, () => undefined, { timeoutMs: 80 }),
  { ok: true },
);
assert.equal(senderCalls, 1);

assert.deepEqual(
  await bridge.deliverComposerAttachment(validPayload, () => true, { timeoutMs: 80 }),
  { ok: true },
);
assert.equal(senderCalls, 2);

bridge.setPanelBridgeSender(null);
console.log("BRIDGE_CONTRACT_OK");
"""
        with tempfile.TemporaryDirectory(prefix="sd-bh-bridge-") as tmp:
            script = Path(tmp) / "test_bridge.mjs"
            script.write_text(harness, encoding="utf-8")
            done = subprocess.run(
                [node, str(script), str(BRIDGE_TS)],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(done.returncode, 0, f"stdout={done.stdout}\nstderr={done.stderr}")
            self.assertIn("BRIDGE_CONTRACT_OK", done.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
