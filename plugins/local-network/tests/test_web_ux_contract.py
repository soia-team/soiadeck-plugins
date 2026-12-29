"""Contract tests for local-network web UX state machine, UI ratchet, i18n, and build info."""

from __future__ import annotations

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
LIFECYCLE_TS = WEB_ROOT / "src" / "pages" / "Network" / "network-lifecycle.ts"
TOOLS_DIR = REPO_ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import check_ui_ratchet  # noqa: E402
import web_bundle  # noqa: E402

LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE")
PLACEHOLDER_RE = re.compile(r"\{([A-Za-z0-9_]+)\}")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")


def _placeholders(text: str) -> set[str]:
    return set(PLACEHOLDER_RE.findall(text))


class LocalNetworkWebUxContractTests(unittest.TestCase):
    def test_manifest_version_bumped_and_web_declared(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["plugin_id"], "local-network")
        self.assertEqual(manifest["version"], "0.2.2")
        self.assertEqual(manifest["entrypoints"]["web"], web_bundle.WEB_ENTRY)

    def test_ui_ratchet_is_zero_debt(self) -> None:
        counts = check_ui_ratchet.measure_plugin_web(WEB_ROOT / "src")
        self.assertEqual(
            counts,
            {"raw_controls": 0, "inline_styles": 0, "hex_colors": 0},
            f"Expected zero UI ratchet debt for local-network, got {counts}",
        )

    def test_five_locale_message_and_error_catalogs_are_complete(self) -> None:
        for stem in ("messages", "error-messages"):
            meta_path = I18N_ROOT / f"{stem}.meta.json"
            self.assertTrue(meta_path.is_file(), f"Missing {meta_path}")
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            self.assertEqual(meta.get("schema_version"), 1)
            self.assertEqual(meta.get("namespace"), "local-network")

            ref_messages: dict[str, str] | None = None
            ref_placeholders: dict[str, set[str]] | None = None
            for locale in LOCALES:
                path = I18N_ROOT / f"{stem}.{locale}.json"
                self.assertTrue(path.is_file(), f"Missing {path}")
                doc = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(doc.get("schema_version"), 1)
                self.assertEqual(doc.get("namespace"), "local-network")
                self.assertEqual(doc.get("locale"), locale)
                msgs = doc.get("messages")
                self.assertIsInstance(msgs, dict)
                self.assertGreater(len(msgs), 0)
                for key, val in msgs.items():
                    self.assertTrue(key.startswith("local-network."), f"Bad key prefix: {key}")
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
            self.assertEqual(set(meta_args), set(expected_args), f"args keys mismatch in {meta_path.name}")
            for key, expected_list in expected_args.items():
                self.assertEqual(set(meta_args[key]), set(expected_list), f"args mismatch for {key} in {meta_path.name}")

    def test_host_sdk_lock_and_released_build_info_match_sources(self) -> None:
        lock = web_bundle.read_lock_doc(PLUGIN_ROOT)
        self.assertEqual(lock["schema"], web_bundle.LOCK_SCHEMA)
        info_path = WEB_ROOT / web_bundle.RELEASED_BUILD_INFO
        self.assertTrue(info_path.is_file(), f"Missing {info_path}")
        info = json.loads(info_path.read_text(encoding="utf-8"))
        self.assertEqual(info.get("source_digest"), web_bundle.source_digest(PLUGIN_ROOT))
        self.assertEqual(info.get("host_commit"), lock["host_commit"])
        if "sdk_digest" in lock:
            self.assertEqual(info.get("sdk_digest"), lock["sdk_digest"])
        files = info.get("files")
        self.assertIsInstance(files, dict)
        self.assertEqual(set(files), set(web_bundle.WEB_DIST_FILES))
        for name, digest in files.items():
            self.assertRegex(str(digest), SHA256_HEX_RE, f"Invalid sha256 for {name}")

    def test_network_lifecycle_state_machine_under_node_strip_types(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node runtime is required to execute network-lifecycle.ts contract test")
        self.assertTrue(LIFECYCLE_TS.is_file(), f"Missing {LIFECYCLE_TS}")

        harness = r"""
import assert from "node:assert/strict";
import fs from "node:fs";
import module from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";

const tsPath = process.argv[2];
const tmpDir = path.dirname(process.argv[1]);
const source = fs.readFileSync(tsPath, "utf8");
const js = module.stripTypeScriptTypes(source);
const jsPath = path.join(tmpDir, "network-lifecycle.mjs");
fs.writeFileSync(jsPath, js, "utf8");
const lc = await import(pathToFileURL(jsPath).href);

const idle = lc.createIdleNetworkOp("probe");
assert.equal(idle.phase, "idle");
assert.equal(lc.isNetworkOpActive(idle), false);
assert.equal(lc.isNetworkOpFailedOrTimedOut(idle), false);

// Running -> succeeded transition.
const started = lc.createNetworkOp("probe", 1000);
assert.equal(lc.isNetworkOpActive(started), true);
assert.equal(lc.formatNetworkElapsedSeconds(started.startedAt, 4900), 3);
const done = lc.completeNetworkOp(started, 5200);
assert.equal(done.phase, "succeeded");
assert.equal(lc.isNetworkOpActive(done), false);
assert.equal(lc.isNetworkOpFailedOrTimedOut(done), false);

// Running -> failed / timed_out / cancelled transitions.
const failed = lc.failNetworkOp(started, 6000, "local-network.probe_failed", "boom");
assert.equal(failed.phase, "failed");
assert.equal(lc.isNetworkOpFailedOrTimedOut(failed), true);

const timedOut = lc.timeoutNetworkOp(started, 36000);
assert.equal(timedOut.phase, "timed_out");
assert.equal(timedOut.errorCode, "local-network.timeout");
assert.equal(lc.isNetworkOpFailedOrTimedOut(timedOut), true);

const cancelled = lc.cancelNetworkOp(started, 2500);
assert.equal(cancelled.phase, "cancelled");
assert.equal(lc.isNetworkOpActive(cancelled), false);
// Cancelling a settled op must be a no-op.
assert.equal(lc.cancelNetworkOp(done, 9000).phase, "succeeded");

// Duplicate trigger guards.
assert.equal(lc.canTriggerProbe({ probing: false, offline: false, noPerm: false }), true);
assert.equal(lc.canTriggerProbe({ probing: true, offline: false, noPerm: false }), false);
assert.equal(lc.canTriggerProbe({ probing: false, offline: true, noPerm: false }), false);
assert.equal(lc.canTriggerProbe({ probing: false, offline: false, noPerm: true }), false);
assert.equal(lc.canTriggerRefresh({ refreshing: false, probing: false, offline: false, noPerm: false }), true);
assert.equal(lc.canTriggerRefresh({ refreshing: true, probing: false, offline: false, noPerm: false }), false);
assert.equal(lc.canTriggerRefresh({ refreshing: false, probing: true, offline: false, noPerm: false }), false);
assert.equal(lc.canTriggerRefresh({ refreshing: false, probing: false, offline: true, noPerm: false }), false);
assert.equal(lc.canTriggerRefresh({ refreshing: false, probing: false, offline: false, noPerm: true }), false);

// Banner precedence order.
const base = {
  offline: false,
  noPerm: false,
  probing: false,
  refreshing: false,
  hasError: false,
  hasData: true,
  hasInterface: true,
  seriesCount: 5,
};
assert.equal(lc.resolveNetworkBannerState({ ...base, offline: true, noPerm: true, probing: true }), "offline");
assert.equal(lc.resolveNetworkBannerState({ ...base, noPerm: true, probing: true }), "no_perm");
assert.equal(lc.resolveNetworkBannerState({ ...base, probing: true, refreshing: true }), "probing");
assert.equal(lc.resolveNetworkBannerState({ ...base, refreshing: true, hasError: true }), "scanning");
assert.equal(lc.resolveNetworkBannerState({ ...base, hasError: true }), "error");
assert.equal(lc.resolveNetworkBannerState({ ...base, hasInterface: false, seriesCount: 0 }), "no_devices");
assert.equal(lc.resolveNetworkBannerState(base), "ready");
assert.equal(lc.resolveNetworkBannerState({ ...base, hasData: false, hasInterface: false, seriesCount: 0 }), "idle");

// Error code extraction.
assert.equal(lc.extractNetworkErrorCode(null), "request.failed");
assert.equal(lc.extractNetworkErrorCode("local-network.timeout"), "local-network.timeout");
assert.equal(lc.extractNetworkErrorCode({ code: "permission.capability_denied" }), "permission.capability_denied");
assert.equal(lc.extractNetworkErrorCode({ status: 403 }), "http.403");
assert.equal(lc.extractNetworkErrorCode(new Error("net down")), "net down");

console.log("LOCAL_NETWORK_LIFECYCLE_OK");
"""
        with tempfile.TemporaryDirectory(prefix="sd-net-lc-") as tmp:
            script = Path(tmp) / "test_network_lifecycle.mjs"
            script.write_text(harness, encoding="utf-8")
            done = subprocess.run(
                [node, str(script), str(LIFECYCLE_TS)],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(done.returncode, 0, f"stdout={done.stdout}\nstderr={done.stderr}")
            self.assertIn("LOCAL_NETWORK_LIFECYCLE_OK", done.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
