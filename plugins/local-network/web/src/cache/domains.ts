export const PLUGIN_ID = "local-network" as const;

export const PLUGIN_DOMAINS = {

  applications: "local-network:applications",

  throughput: "local-network:throughput",

  probe: "local-network:probe",
} as const;

export type PluginDomain = (typeof PLUGIN_DOMAINS)[keyof typeof PLUGIN_DOMAINS];

export type CacheKeySegment = string | number | boolean | null;

export interface CacheKeyDomain {
  readonly prefix: readonly CacheKeySegment[];
  readonly domain: PluginDomain;
}

export const CACHE_KEY_DOMAINS: readonly CacheKeyDomain[] = [
  { prefix: ["network", "apps"], domain: PLUGIN_DOMAINS.applications },
  { prefix: ["network", "apps-history"], domain: PLUGIN_DOMAINS.applications },
  { prefix: ["network", "live"], domain: PLUGIN_DOMAINS.throughput },
  { prefix: ["network", "history"], domain: PLUGIN_DOMAINS.throughput },
  { prefix: ["network", "probe"], domain: PLUGIN_DOMAINS.probe },
] as const;

function startsWith(key: readonly CacheKeySegment[], prefix: readonly CacheKeySegment[]): boolean {
  if (key.length < prefix.length) return false;
  for (let i = 0; i < prefix.length; i += 1) {
    if (key[i] !== prefix[i]) return false;
  }
  return true;
}

export function domainForCacheKey(key: readonly CacheKeySegment[]): PluginDomain | undefined {
  let best: CacheKeyDomain | undefined;
  for (const entry of CACHE_KEY_DOMAINS) {
    if (!startsWith(key, entry.prefix)) continue;
    if (!best || entry.prefix.length > best.prefix.length) best = entry;
  }
  return best?.domain;
}
