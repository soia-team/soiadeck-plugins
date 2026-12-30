"""Contract tests for ios-simulator web UX state machine, UI ratchet, i18n, and build info."""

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
LIFECYCLE_TS = WEB_ROOT / "src" / "pages" / "IosSim" / "sim-lifecycle.ts"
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


class IosSimulatorWebUxContractTests(unittest.TestCase):
    def test_manifest_version_bumped_and_web_declared(self) -> None:
        manifest = json.loads((PLUGIN_ROOT / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["plugin_id"], "ios-simulator")
        self.assertEqual(manifest["version"], "0.1.3")
        self.assertEqual(manifest["entrypoints"]["web"], web_bundle.WEB_ENTRY)

    def test_ui_ratchet_is_zero_debt(self) -> None:
        counts = check_ui_ratchet.measure_plugin_web(WEB_ROOT / "src")
        self.assertEqual(
            counts,
            {"raw_controls": 0, "inline_styles": 0, "hex_colors": 0},
            f"Expected zero UI ratchet debt for ios-simulator, got {counts}",
        )

    def test_five_locale_message_and_error_catalogs_are_complete(self) -> None:
        for stem in ("messages", "error-messages"):
            meta_path = I18N_ROOT / f"{stem}.meta.json"
            self.assertTrue(meta_path.is_file(), f"Missing {meta_path}")
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            self.assertEqual(meta.get("schema_version"), 1)
            self.assertEqual(meta.get("namespace"), "ios-simulator")

            ref_messages: dict[str, str] | None = None
            ref_placeholders: dict[str, set[str]] | None = None
            for locale in LOCALES:
                path = I18N_ROOT / f"{stem}.{locale}.json"
                self.assertTrue(path.is_file(), f"Missing {path}")
                doc = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(doc.get("schema_version"), 1)
                self.assertEqual(doc.get("namespace"), "ios-simulator")
                self.assertEqual(doc.get("locale"), locale)
                msgs = doc.get("messages")
                self.assertIsInstance(msgs, dict)
                self.assertGreater(len(msgs), 0)
                for key, val in msgs.items():
                    self.assertTrue(key.startswith("ios-simulator."), f"Bad key prefix: {key}")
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

    def test_sim_lifecycle_state_machine_under_node_strip_types(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("node runtime is required to execute sim-lifecycle.ts contract test")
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
const jsPath = path.join(tmpDir, "sim-lifecycle.mjs");
fs.writeFileSync(jsPath, js, "utf8");
const lc = await import(pathToFileURL(jsPath).href);

// Optimistic boot transition and busy guards.
const boot0 = lc.createSimOpEntry("boot", 1000, "udid-1", "iPhone 18");
assert.equal(lc.isActiveSimOp(boot0), true);
assert.equal(lc.isSimActionBusy(boot0, "boot"), true);
assert.equal(lc.isSimActionBusy(boot0, "shutdown"), false);
assert.equal(lc.isSimDevicePowerBusy(boot0), true);
assert.equal(lc.isSimCaptureBusy(boot0), false);
assert.equal(lc.resolveSimDisplayStatus("off", false, false, boot0), "booting");

const boot1 = lc.transitionSimOpOnPoll(boot0);
assert.equal(boot1.phase, "polling");
assert.equal(lc.isActiveSimOp(boot1), true);
assert.equal(lc.hasDeviceReachedTargetState("boot", { pane_state: "boot", device_udid: "udid-1" }, "udid-1"), false);
assert.equal(lc.hasDeviceReachedTargetState("boot", { pane_state: "ok", device_udid: "udid-2" }, "udid-1"), false);
assert.equal(lc.hasDeviceReachedTargetState("boot", { pane_state: "ok", device_udid: "udid-1" }, "udid-1"), true);

const bootOk = lc.transitionSimOpOnSuccess(boot1, 6500);
assert.equal(lc.isActiveSimOp(bootOk), false);
assert.equal(lc.isSimDevicePowerBusy(bootOk), false);
assert.equal(lc.formatElapsedSeconds(boot0.startedAt, bootOk.finishedAt), 5);
assert.equal(lc.resolveSimDisplayStatus("ok", false, false, bootOk), "running");
assert.equal(lc.resolveSimDisplayStatus("ok", true, false, bootOk), "recording");

// Restart and shutdown transitions.
const restart = lc.createSimOpEntry("restart", 2000, "udid-1", "iPhone 18");
assert.equal(lc.resolveSimDisplayStatus("ok", false, false, restart), "restarting");
assert.equal(lc.isSimDevicePowerBusy(restart), true);
const shutdown = lc.createSimOpEntry("shutdown", 3000, "udid-1", "iPhone 18");
assert.equal(lc.resolveSimDisplayStatus("ok", false, false, shutdown), "shutting_down");
assert.equal(lc.hasDeviceReachedTargetState("shutdown", { pane_state: "off", device_udid: "udid-1" }, "udid-1"), true);
assert.equal(lc.hasDeviceReachedTargetState("shutdown", { pane_state: "ok", device_udid: "udid-1" }, "udid-1"), false);

// Capture and reconnect transitions.
const cap = lc.createSimOpEntry("screenshot", 4000, "udid-1", "iPhone 18");
assert.equal(lc.isSimCaptureBusy(cap), true);
assert.equal(lc.isSimDevicePowerBusy(cap), false);
assert.equal(lc.resolveSimDisplayStatus("ok", false, false, cap), "capturing");
const recStart = lc.createSimOpEntry("record_start", 4100, "udid-1", "iPhone 18");
assert.equal(lc.resolveSimDisplayStatus("ok", false, false, recStart), "recording_starting");
const recStop = lc.createSimOpEntry("record_stop", 4200, "udid-1", "iPhone 18");
assert.equal(lc.resolveSimDisplayStatus("ok", true, false, recStop), "recording_stopping");
const reconn = lc.createSimOpEntry("reconnect", 4300, "udid-1", "iPhone 18");
assert.equal(lc.resolveSimDisplayStatus("lost", false, false, reconn), "reconnecting");
assert.equal(lc.hasDeviceReachedTargetState("reconnect", { pane_state: "ok", stream_connected: false }), false);
assert.equal(lc.hasDeviceReachedTargetState("reconnect", { pane_state: "ok", stream_connected: true }), true);

// Failure transition and error view mapping.
const failed = lc.transitionSimOpOnFailure(boot1, 8000, "ios_simulator.timeout", "timed out");
assert.equal(failed.phase, "failed");
assert.equal(lc.isActiveSimOp(failed), false);
assert.equal(lc.resolveSimErrorView("ios_simulator.timeout").messageKey, "ios-simulator.error.timeout");
assert.equal(lc.resolveSimErrorView("ios_simulator.timeout").retryable, true);
assert.equal(lc.resolveSimErrorView("ios_simulator.platform_unsupported").retryable, false);
assert.equal(lc.resolveSimErrorView("ios_simulator.takeover_required").retryable, false);
assert.equal(lc.resolveSimErrorView(null, "noxcode").messageKey, "ios-simulator.error.xcode_unavailable");
assert.equal(lc.resolveSimErrorView(null, "nosim").messageKey, "ios-simulator.error.no_devices");
assert.equal(lc.resolveSimErrorView(null, "fail").messageKey, "ios-simulator.error.simctl_failed");
assert.equal(lc.resolveSimErrorView("ios_simulator.shutdown_failed").messageKey, "ios-simulator.error.shutdown_failed");
assert.equal(lc.resolveSimErrorView("ios_simulator.restart_failed").messageKey, "ios-simulator.error.restart_failed");

// Empty/error display states without active op.
assert.equal(lc.resolveSimDisplayStatus("noxcode", false, false, null), "noxcode");
assert.equal(lc.resolveSimDisplayStatus("nosim", false, false, null), "nosim");
assert.equal(lc.resolveSimDisplayStatus("fail", false, false, null), "fail");
assert.equal(lc.resolveSimDisplayStatus("busy", false, false, null), "busy");
assert.equal(lc.resolveSimDisplayStatus("lost", false, false, null), "lost");
assert.equal(lc.resolveSimDisplayStatus("off", false, false, null), "off");
assert.equal(lc.resolveSimDisplayStatus("ok", false, true, null), "loading");

console.log("IOS_SIM_LIFECYCLE_OK");
"""
        with tempfile.TemporaryDirectory(prefix="sd-iossim-lc-") as tmp:
            script = Path(tmp) / "test_sim_lifecycle.mjs"
            script.write_text(harness, encoding="utf-8")
            done = subprocess.run(
                [node, str(script), str(LIFECYCLE_TS)],
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(done.returncode, 0, f"stdout={done.stdout}\nstderr={done.stderr}")
            self.assertIn("IOS_SIM_LIFECYCLE_OK", done.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
