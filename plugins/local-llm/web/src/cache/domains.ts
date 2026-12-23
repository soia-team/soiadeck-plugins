export const PLUGIN_ID = "local-llm" as const;

export const PLUGIN_DOMAINS = {
  modelCatalog: "local-llm:model_catalog",
  market: "local-llm:market",
  engines: "local-llm:engines",
  chat: "local-llm:chat",
  logs: "local-llm:logs",
} as const;

export type PluginDomain = (typeof PLUGIN_DOMAINS)[keyof typeof PLUGIN_DOMAINS];

export type CacheKeySegment = string | number | boolean | null;

export interface CacheKeyDomain {
  readonly prefix: readonly CacheKeySegment[];
  readonly domain: PluginDomain;
}

export const CACHE_KEY_DOMAINS: readonly CacheKeyDomain[] = [
  { prefix: ["models"], domain: PLUGIN_DOMAINS.modelCatalog },
  { prefix: ["settings", "models-dir"], domain: PLUGIN_DOMAINS.modelCatalog },
  { prefix: ["market"], domain: PLUGIN_DOMAINS.market },
  { prefix: ["engines"], domain: PLUGIN_DOMAINS.engines },
  { prefix: ["settings", "ports"], domain: PLUGIN_DOMAINS.engines },
  { prefix: ["chat"], domain: PLUGIN_DOMAINS.chat },
  { prefix: ["logs"], domain: PLUGIN_DOMAINS.logs },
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
