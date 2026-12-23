import { useEffect, useRef } from "react";
import { API_PATHS } from "@soiadeck/client-sdk-ts/api-paths";
import { createLatestRequest, createStore, useStore } from "@soiadeck/cache-core-ts";
import type { PluginRouteProps } from "@soiadeck/plugin-api-ts";
import type { EnginesResponse, ModelsResponse } from "../types/dto";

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
    throw new Error("local-llm: host.cache is not bound; mount plugin pages through PluginRouteProps.host.cache");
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
  error: string | null;
  loading: boolean;
  updatedAt: number | null;
}

const empty = (): Slot<ModelsResponse> => ({ data: null, error: null, loading: true, updatedAt: null });

export const modelsStore = createStore<Slot<ModelsResponse>>(empty());

const modelsRequest = createLatestRequest<ModelsResponse>();

export const refreshModels = async (force = false): Promise<boolean> => {
  const result = await modelsRequest.run(
    () =>
      cacheLoad<ModelsResponse>(
        force ? ["models", "refresh"] : ["models"],
        API_PATHS.models,
        force ? { refresh: 1 } : undefined,
      ),
    (outcome) => {
      if (outcome.status === "success") {
        modelsStore.set({ data: outcome.value, error: null, loading: false, updatedAt: Date.now() });
      } else {
        modelsStore.set({ ...modelsStore.get(), error: (outcome.error as Error).message, loading: false });
      }
    },
  );
  return result.status === "success";
};

export const cancelModelsRefresh = (): void => modelsRequest.cancel();

const modelsViewers = createStore(0);

export const modelsViewerCount = (): number => modelsViewers.get();

export const subscribeModelsViewers = (listener: () => void): (() => void) => modelsViewers.subscribe(listener);

export function useModelsSlot(): Slot<ModelsResponse> {
  useEffect(() => {
    modelsViewers.set((count) => count + 1);
    return () => modelsViewers.set((count) => Math.max(0, count - 1));
  }, []);
  return useStore(modelsStore);
}

export function useModelsLazy(loader: () => void): Slot<ModelsResponse> {
  const s = useModelsSlot();
  const once = useRef(false);
  useEffect(() => {
    if (once.current) return;
    once.current = true;
    loader();
  }, [loader]);
  return s;
}

/** The Engines page uses the same owner store and latest-request guard as Models. */
export interface EnginesSlot {
  data: EnginesResponse | null;
  error: unknown;
  loading: boolean;
  updatedAt: number | null;
}

const enginesStore = createStore<EnginesSlot>({ data: null, error: null, loading: true, updatedAt: null });
const enginesRequest = createLatestRequest<EnginesResponse>();

export async function refreshEngines(refresh = false): Promise<boolean> {
  const previous = enginesStore.get();
  enginesStore.set({ ...previous, loading: previous.data === null });
  const result = await enginesRequest.run(
    () =>
      cacheLoad<EnginesResponse>(
        refresh ? ["engines", "list", "refresh"] : ["engines", "list"],
        API_PATHS.engines,
        refresh ? { refresh: 1 } : undefined,
      ),
    (outcome) => {
      if (outcome.status === "success") {
        enginesStore.set({ data: outcome.value, error: null, loading: false, updatedAt: Date.now() });
      } else {
        enginesStore.set({ ...enginesStore.get(), error: outcome.error, loading: false });
      }
    },
  );
  return result.status === "success";
}

export const cancelEnginesRefresh = (): void => enginesRequest.cancel();

export function useEnginesSlot(): EnginesSlot {
  return useStore(enginesStore);
}
