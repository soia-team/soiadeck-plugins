import type { Locale } from "@soiadeck/i18n-ts";
import deDE from "../../i18n/error-messages.de-DE.json";
import enUS from "../../i18n/error-messages.en-US.json";
import jaJP from "../../i18n/error-messages.ja-JP.json";
import zhCN from "../../i18n/error-messages.zh-CN.json";
import zhTW from "../../i18n/error-messages.zh-TW.json";

const TEXTS: Record<string, Record<string, string>> = {
  "de-DE": deDE.messages,
  "en-US": enUS.messages,
  "ja-JP": jaJP.messages,
  "zh-CN": zhCN.messages,
  "zh-TW": zhTW.messages,
};

// The host catalog does not know plugin-owned codes, so their display codes live here.
const DISPLAY_CODES: Record<string, string> = {
  "local-network.sampling_pending": "NET-1001",
  "local-network.interface_unavailable": "NET-1002",
  "local-network.counters_unavailable": "NET-1003",
  "local-network.sampling_failed": "NET-1004",
  "local-network.apps_sampling_pending": "NET-1101",
  "local-network.apps_collection_failed": "NET-1102",
  "local-network.apps_module_unavailable": "NET-1103",
  "local-network.app_history_unavailable": "NET-1201",
  "local-network.history_unavailable": "NET-1202",
  "local-network.probe_failed": "NET-1301",
};

export function networkErrorText(code: string | undefined, locale: Locale) {
  if (!code || !Object.hasOwn(DISPLAY_CODES, code)) return null;
  const key = code.replace("local-network.", "local-network.error.");
  const summary = TEXTS[locale]?.[key] ?? TEXTS["en-US"][key];
  return summary ? { summary, displayCode: DISPLAY_CODES[code] } : null;
}
