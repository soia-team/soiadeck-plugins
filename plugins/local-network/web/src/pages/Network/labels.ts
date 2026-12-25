import type { usePluginMessages } from "../../i18n";
import type { NetAppRow, NetAppsResponse } from "./types";

type Translate = ReturnType<typeof usePluginMessages>["t"];

export const PROBE_TARGETS = [
  { nameKey: "local-network.network.probe.target_baidu", url: "https://www.baidu.com", abroad: false },
  { nameKey: "local-network.network.probe.target_aliyun", url: "https://www.aliyun.com", abroad: false },
  { nameKey: "local-network.network.probe.target_cloudflare", url: "https://1.1.1.1", abroad: true },
  { nameKey: "local-network.network.probe.target_github", url: "https://api.github.com", abroad: true },
  { nameKey: "local-network.network.probe.target_anthropic", url: "https://api.anthropic.com", abroad: true },
  { nameKey: "local-network.network.probe.target_google", url: "https://www.google.com", abroad: true },
] as const;

export function targetName(t: Translate, target: { name: string; url: string }): string {
  const known = PROBE_TARGETS.find((item) => item.url === target.url);
  return known ? t(known.nameKey) : target.name;
}

const LINK_KEYS = {
  wan: { label: "local-network.network.link.wan.label", desc: "local-network.network.link.wan.desc" },
  proxy: { label: "local-network.network.link.proxy.label", desc: "local-network.network.link.proxy.desc" },
  local: { label: "local-network.network.link.local.label", desc: "local-network.network.link.local.desc" },
  lan: { label: "local-network.network.link.lan.label", desc: "local-network.network.link.lan.desc" },
  other: { label: "local-network.network.link.other.label", desc: "local-network.network.link.other.desc" },
} as const;

export function linkLegend(t: Translate, link: NetAppRow["link"], fallback: NetAppsResponse["legend"]) {
  const keys = Object.hasOwn(LINK_KEYS, link) ? LINK_KEYS[link] : null;
  return keys ? { label: t(keys.label), desc: t(keys.desc) } : (fallback[link] ?? { label: link, desc: "" });
}

const GEO_NOTE_KEYS = {
  ready: "local-network.network.apps.geo_note.ready",
  missing: "local-network.network.apps.geo_note.missing",
} as const;

export function geoNote(t: Translate, apps: Pick<NetAppsResponse, "geo_note" | "geo_note_code">): string {
  const code = apps.geo_note_code;
  return code === "ready" || code === "missing" ? t(GEO_NOTE_KEYS[code]) : apps.geo_note;
}
