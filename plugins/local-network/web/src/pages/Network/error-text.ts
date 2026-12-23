import type { Locale } from "@soiadeck/i18n-ts";
import declaration from "../../i18n/error-codes.json";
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

// The host catalog does not know plugin-owned codes, so the plugin declares its own.
const DISPLAY_CODES = new Map(declaration.entries.map((entry) => [entry.code, entry.display_code]));

export function networkErrorText(code: string | undefined, locale: Locale) {
  const displayCode = code ? DISPLAY_CODES.get(code) : undefined;
  if (!code || !displayCode) return null;
  const key = code.replace("local-network.", "local-network.error.");
  const summary = TEXTS[locale]?.[key] ?? TEXTS["en-US"][key];
  return summary ? { summary, displayCode } : null;
}
