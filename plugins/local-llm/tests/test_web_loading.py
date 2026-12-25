"""Web UI loading, self-fetching, slow-load fallback and failure-retry regression tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
WEB_SRC = ROOT / "web" / "src"
LOCALES = ("zh-CN", "en-US", "ja-JP", "zh-TW", "de-DE")
SLOW_KEYS = (
    "local-llm.common.loading-slow.title",
    "local-llm.common.loading-slow.description",
    "local-llm.common.loading-slow.retry",
)

BROWSER_PROBE_JS = r"""
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
import { join } from "node:path";

const hostRepo = process.env.SOIADECK_HOST_REPO;
const shotDir = process.env.SOIADECK_UI_SHOT_DIR || "";
const { until, withMachine } = await import(join(hostRepo, "tests/agentic-e2e/support/local-llm-plugin-777-1820.ts"));
const require = createRequire(join(hostRepo, "tests/agentic-e2e/package.json"));
const { chromium } = require("playwright");

if (shotDir) mkdirSync(shotDir, { recursive: true });

await withMachine(async (machine) => {
  machine.installEngine();
  machine.addModel("Alpha");
  machine.addModel("Beta");
  const manifest = JSON.parse(
    (await import("node:fs")).readFileSync(join(process.env.E2E_LOCAL_LLM_PLUGIN, "soiadeck-plugin.json"), "utf8"),
  );
  const version = manifest.version;
  await machine.openMarket(version);
  await machine.boot();
  await machine.install(version);
  await until(async () => (await machine.pluginRow())?.runtime === "ready", "local-llm ready");
  await machine.model("Alpha");
  const onboarding = await machine.get("/api/onboarding");
  if (onboarding.body.seen !== true && typeof onboarding.body.version === "number") {
    await machine.post("/api/onboarding?action=seen", { expected_version: onboarding.body.version });
  }

  const browser = await chromium.launch({ headless: true });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const baseUrl = `http://127.0.0.1:${machine.backend.ports.backendPort}`;
    if (machine.backend.token) {
      await context.addCookies([
        { name: "soiadeck_local_access", value: machine.backend.token, url: baseUrl, httpOnly: true, sameSite: "Strict" },
      ]);
    }
    const page = await context.newPage();
    const pageErrors = [];
    page.on("pageerror", (err) => pageErrors.push(String(err)));

    await page.goto(`${baseUrl}/`, { waitUntil: "domcontentloaded" });
    await page.evaluate(() => {
      localStorage.setItem("soiadeck.locale", "zh-CN");
      localStorage.setItem("soiadeck.theme", "light");
      localStorage.setItem("soiadeck.onboarding.seen", "1");
    });

    const open = async (hash) => {
      await page.goto("about:blank");
      await page.goto(`${baseUrl}/#${hash}`, { waitUntil: "domcontentloaded" });
      await page.locator('[data-plugin-frame="local-llm"][data-plugin-frame-ready]').waitFor({ timeout: 30_000 });
      return page.frameLocator('iframe[data-testid="plugin-frame"]');
    };

    // 1. All four pages render real content when installed from market package.
    let modelsGetCount = 0;
    const onModelsReq = (req) => {
      if (req.method() === "GET" && new URL(req.url()).pathname === "/api/plugins/local-llm/models") {
        modelsGetCount += 1;
      }
    };
    page.on("request", onModelsReq);

    const installed = await open("/works/llm/installed");
    await installed.getByText("Alpha").first().waitFor({ state: "visible", timeout: 15_000 });
    await installed.getByText("Beta").first().waitFor({ state: "visible", timeout: 15_000 });
    if (modelsGetCount < 1) throw new Error("Expected initial GET /models on mount");
    if (shotDir) await page.screenshot({ path: join(shotDir, "local-llm-01-installed.png") });

    // 2. Polling respects >=5s interval while visible and stops completely when hidden or unmounted.
    const countAfterLoad = modelsGetCount;
    await page.waitForTimeout(3_000);
    if (modelsGetCount !== countAfterLoad) {
      throw new Error(`Polled too early (<5s): before=${countAfterLoad} after=${modelsGetCount}`);
    }
    await page.waitForTimeout(3_000);
    if (modelsGetCount <= countAfterLoad) {
      throw new Error(`Expected visible poll after >=5s: before=${countAfterLoad} after=${modelsGetCount}`);
    }

    const pluginFrame = page.frames().find((f) => f.url().includes("/plugin-web/"));
    await pluginFrame.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, get: () => true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    const countWhileHiddenStart = modelsGetCount;
    await page.waitForTimeout(6_000);
    if (modelsGetCount !== countWhileHiddenStart) {
      throw new Error(`Polling did not stop while hidden: before=${countWhileHiddenStart} after=${modelsGetCount}`);
    }

    // Leave the page and verify no resident timer keeps firing.
    await page.goto(`${baseUrl}/#/desk/home`, { waitUntil: "domcontentloaded" });
    const countAfterLeave = modelsGetCount;
    await page.waitForTimeout(6_000);
    if (modelsGetCount !== countAfterLeave) {
      throw new Error(`Polling did not stop after unmount: before=${countAfterLeave} after=${modelsGetCount}`);
    }
    page.off("request", onModelsReq);

    const market = await open("/works/llm/market");
    await market.locator('[data-testid="market-table-card"], [data-testid="market-empty-retry"]').first().waitFor({
      state: "visible",
      timeout: 30_000,
    });
    if (shotDir) await page.screenshot({ path: join(shotDir, "local-llm-02-market.png") });

    const engines = await open("/works/llm/engines");
    await engines.getByTestId("engine-card-mlx_lm").waitFor({ state: "visible", timeout: 15_000 });
    await engines.getByTestId("gateway-section").waitFor({ state: "visible", timeout: 15_000 });
    await engines.getByTestId("ports-card").waitFor({ state: "visible", timeout: 15_000 });
    await engines.getByTestId("services-section").waitFor({ state: "visible", timeout: 15_000 });
    if (shotDir) await page.screenshot({ path: join(shotDir, "local-llm-03-engines.png") });

    const router = await open("/works/llm/router");
    await router.getByTestId("llm-router-content").waitFor({ state: "visible", timeout: 15_000 });
    await router.getByText("Alpha").first().waitFor({ state: "visible", timeout: 15_000 });
    if (shotDir) await page.screenshot({ path: join(shotDir, "local-llm-04-router.png") });

    // 3. Failure state shows reason, enables rescan, and recovers on retry.
    let failModels = true;
    await page.route("**/api/plugins/local-llm/models**", async (route) => {
      if (failModels) {
        return route.fulfill({
          status: 503,
          contentType: "application/json",
          body: JSON.stringify({ error: { code: "storage.control_unavailable", message: "models backend unavailable" } }),
        });
      }
      return route.continue();
    });
    const failedInstalled = await open("/works/llm/installed");
    const errBanner = failedInstalled.getByTestId("models-error-banner");
    await errBanner.waitFor({ state: "visible", timeout: 15_000 });
    const errText = (await errBanner.textContent()) || "";
    if (!errText.trim()) throw new Error("Error banner is empty");
    if (await failedInstalled.getByTestId("models-rescan").isDisabled()) {
      throw new Error("Rescan button must remain clickable after load failure");
    }
    if (shotDir) await page.screenshot({ path: join(shotDir, "local-llm-05-installed-error.png") });

    failModels = false;
    await failedInstalled.getByTestId("models-error-retry").click();
    await failedInstalled.getByText("Alpha").first().waitFor({ state: "visible", timeout: 15_000 });
    await page.unroute("**/api/plugins/local-llm/models**");

    // 4. Slow loading (>5s) shows explanation + retry button and recovers when retried.
    let slowOnce = true;
    await page.route("**/api/plugins/local-llm/models**", async (route) => {
      if (slowOnce) {
        slowOnce = false;
        await new Promise((resolve) => setTimeout(resolve, 12_000));
        return route.abort().catch(() => undefined);
      }
      return route.continue();
    });
    const slowInstalled = await open("/works/llm/installed");
    await slowInstalled.getByTestId("models-slow-banner").waitFor({ state: "visible", timeout: 10_000 });
    if (await slowInstalled.getByTestId("models-rescan").isDisabled()) {
      throw new Error("Rescan button must become clickable once loading is slow");
    }
    if (shotDir) await page.screenshot({ path: join(shotDir, "local-llm-06-installed-slow.png") });
    await slowInstalled.getByTestId("models-slow-banner-retry").click();
    await slowInstalled.getByText("Alpha").first().waitFor({ state: "visible", timeout: 15_000 });
    await page.unroute("**/api/plugins/local-llm/models**");

    if (pageErrors.length > 0) {
      throw new Error(`Unexpected page errors: ${pageErrors.join("; ")}`);
    }
    console.log("WEB_LOADING_E2E_OK");
  } finally {
    await browser.close();
  }
});
"""


class WebLoadingContracts(unittest.TestCase):
    def test_five_locales_cover_slow_loading_copy(self):
        base_dir = WEB_SRC / "i18n" / "domains" / "common"
        keysets: dict[str, set[str]] = {}
        for locale in LOCALES:
            doc = json.loads((base_dir / f"{locale}.json").read_text(encoding="utf-8"))
            messages = doc.get("messages", {})
            keysets[locale] = set(messages.keys())
            for key in SLOW_KEYS:
                self.assertIn(key, messages, f"{locale} missing {key}")
                self.assertTrue(str(messages[key]).strip(), f"{locale} blank {key}")
        expected = keysets["zh-CN"]
        for locale, keys in keysets.items():
            self.assertEqual(keys, expected, f"common catalog keys differ for {locale}")

    def test_models_slot_self_fetches_and_stops_polling_when_hidden_or_unmounted(self):
        source = (WEB_SRC / "state" / "store.ts").read_text(encoding="utf-8")
        interval_match = re.search(r"MODELS_POLL_INTERVAL_MS\s*=\s*([0-9_]+)", source)
        self.assertIsNotNone(interval_match, "MODELS_POLL_INTERVAL_MS must be defined")
        interval_ms = int(interval_match.group(1).replace("_", ""))
        self.assertGreaterEqual(interval_ms, 5_000)

        self.assertIn("startModelsPolling()", source)
        self.assertIn("stopModelsPolling()", source)
        self.assertIn("visibilitychange", source)
        self.assertIn("removeEventListener(\"visibilitychange\"", source)
        self.assertIn("clearModelsPollTimer()", source)
        self.assertIn("cancelModelsRefresh()", source)
        self.assertIn("if (!isDocumentHidden())", source)

    def test_all_four_pages_guard_against_infinite_skeleton_and_allow_retry(self):
        pages = (
            WEB_SRC / "pages" / "Models" / "Models.tsx",
            WEB_SRC / "pages" / "Market" / "Market.tsx",
            WEB_SRC / "pages" / "Engines" / "Engines.tsx",
            WEB_SRC / "pages" / "Router" / "Router.tsx",
            WEB_SRC / "pages" / "Engines" / "GatewaySection.tsx",
            WEB_SRC / "pages" / "Engines" / "PortsSection.tsx",
            WEB_SRC / "pages" / "Engines" / "ServicesSection.tsx",
        )
        for path in pages:
            source = path.read_text(encoding="utf-8")
            self.assertIn("SlowLoadingBanner", source, f"{path.name} missing SlowLoadingBanner")

        models_source = (WEB_SRC / "pages" / "Models" / "Models.tsx").read_text(encoding="utf-8")
        self.assertIn("allowRescan={!initialLoading || slowLoading}", models_source)
        self.assertIn("retryModels", models_source)
        self.assertIn("models-error-retry", models_source)

    @unittest.skipUnless(os.environ.get("SOIADECK_HOST_REPO"), "set SOIADECK_HOST_REPO to run browser UI probe")
    def test_packaged_plugin_renders_all_four_pages_and_handles_failure_and_slow_load(self):
        host_repo = Path(os.environ["SOIADECK_HOST_REPO"]).resolve()
        self.assertTrue((host_repo / "apps" / "web" / "dist" / "index.html").is_file(), "build apps/web/dist first")
        env = dict(os.environ)
        for key in ("SOIADECK_AGENT_SESSION", "SOIADECK_SESSION_TOKEN"):
            env.pop(key, None)
        env["SOIADECK_HOST_REPO"] = str(host_repo)
        env["E2E_LOCAL_LLM_PLUGIN"] = str(ROOT)
        env["NODE_PATH"] = str(host_repo / "tests" / "agentic-e2e" / "node_modules")
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(host_repo / "tests" / "agentic-e2e" / ".browsers")
        with tempfile.TemporaryDirectory(prefix="sd-llm-web-probe-") as tmp:
            script = Path(tmp) / "probe.mjs"
            script.write_text(BROWSER_PROBE_JS, encoding="utf-8")
            result = subprocess.run(
                ["node", str(script)],
                cwd=str(host_repo),
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            self.assertEqual(
                result.returncode,
                0,
                f"browser probe failed (rc={result.returncode}):\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}",
            )
            self.assertIn("WEB_LOADING_E2E_OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
