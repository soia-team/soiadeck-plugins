import { useEffect } from "react";
import { createLatestRequest, createStore, useStore } from "@soiadeck/cache-core-ts";
import type { PluginRouteProps } from "@soiadeck/plugin-api-ts";
import type { NetworkResponse } from "../types/dto";

export type PluginCachePort = PluginRouteProps["host"]["cache"];
export type CacheLoadRequest = Parameters<PluginCachePort["load"]>[0];
export type CacheQuery = NonNullable<CacheLoadRequest["query"]>;
export type CacheKeySegment = string | number | boolean | null;

let pluginCachePort: PluginCachePort | null = null;

export function bindPluginCache(cache: PluginCachePort | null): void {
  pluginCachePort = cache;
}

export function pluginCache(): PluginCachePort {
  if (!pluginCachePort) {
    throw new Error("local-network: host.cache is not bound; mount plugin pages through PluginRouteProps.host.cache");
  }
  return pluginCachePort;
}

export function cacheLoad<T>(key: readonly CacheKeySegment[], path: string, query?: CacheQuery): Promise<T> {
  const request = query === undefined ? { key, path } : { key, path, query };
  return pluginCache().load(request) as unknown as Promise<T>;
}

export function cacheInvalidate(prefix: readonly CacheKeySegment[]): Promise<void> {
  return pluginCache().invalidate(prefix);
}

export interface Slot<T> {
  data: T | null;
  error: unknown;
  loading: boolean;
  updatedAt: number | null;
}

const empty = (): Slot<NetworkResponse> => ({ data: null, error: null, loading: true, updatedAt: null });

export const networkStore = createStore<Slot<NetworkResponse>>(empty());

const networkRequest = createLatestRequest<NetworkResponse>();

export const refreshNetwork = async (refresh = false): Promise<boolean> => {
  const result = await networkRequest.run(
    async () => {
      if (refresh) {
        await cacheInvalidate(["network", "live"]);
      }
      return cacheLoad<NetworkResponse>(
        ["network", "live"],
        "/api/plugins/local-network/network",
        refresh ? { refresh: 1 } : undefined,
      );
    },
    (outcome) => {
      if (outcome.status === "success") {
        networkStore.set({ data: outcome.value, error: null, loading: false, updatedAt: Date.now() });
      } else {
        networkStore.set({ ...networkStore.get(), error: outcome.error, loading: false });
      }
    },
  );
  return result.status === "success";
};

const POLL_INTERVAL_MS = 5000;

// The page runs isolated from the host scheduler, so it keeps its own slot fresh while mounted.
export function useNetworkSlot(): Slot<NetworkResponse> {
  useEffect(() => {
    const pull = () => {
      if (!document.hidden) void refreshNetwork();
    };
    pull();
    const timer = setInterval(pull, POLL_INTERVAL_MS);
    return () => {
      clearInterval(timer);
      networkRequest.cancel();
    };
  }, []);
  return useStore(networkStore);
}
