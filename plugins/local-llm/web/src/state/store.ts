import { useEffect, useRef } from "react";
import { createLatestRequest, createStore, useStore } from "@soiadeck/cache-core-ts";
import type { PluginRouteProps } from "@soiadeck/plugin-api-ts";
import { apiPath } from "../api/plugin";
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
  errorCause?: unknown;
  loading: boolean;
  updatedAt: number | null;
}

const empty = (): Slot<ModelsResponse> => ({
  data: null,
  error: null,
  errorCause: null,
  loading: true,
  updatedAt: null,
});

export const modelsStore = createStore<Slot<ModelsResponse>>(empty());

const modelsRequest = createLatestRequest<ModelsResponse>();
let modelsInFlight = false;

export const refreshModels = async (force = false): Promise<boolean> => {
  const previous = modelsStore.get();
  modelsInFlight = true;
  try {
    const result = await modelsRequest.run(
      async () => {
        if (force || previous.error !== null) await cacheInvalidate(["models"]);
        return cacheLoad<ModelsResponse>(
          force ? ["models", "refresh"] : ["models"],
          apiPath("/models"),
          force ? { refresh: 1 } : undefined,
        );
      },
      (outcome) => {
        if (outcome.status === "success") {
          modelsStore.set({
            data: outcome.value,
            error: null,
            errorCause: null,
            loading: false,
            updatedAt: Date.now(),
          });
        } else {
          modelsStore.set({
            ...modelsStore.get(),
            error: (outcome.error as Error).message,
            errorCause: outcome.error,
            loading: false,
          });
        }
      },
    );
    return result.status === "success";
  } finally {
    modelsInFlight = false;
  }
};

export const refreshModelsAfterAction = async (): Promise<boolean> => {
  // Backend operations persist runtime state before finishing, so read fresh without ?refresh=1.
  await cacheInvalidate(["models"]).catch(() => undefined);
  return refreshModels(false);
};

export const retryModels = async (): Promise<boolean> => {
  const previous = modelsStore.get();
  modelsStore.set({ ...previous, loading: previous.data === null, error: null, errorCause: null });
  await cacheInvalidate(["models"]).catch(() => undefined);
  return refreshModels(false);
};

export const cancelModelsRefresh = (): void => {
  modelsInFlight = false;
  modelsRequest.cancel();
};

export const MODELS_POLL_INTERVAL_MS = 5_000;

const modelsViewers = createStore(0);
let modelsPollTimer: ReturnType<typeof setTimeout> | null = null;
let modelsPollGeneration = 0;
let modelsVisibilityListening = false;

const isDocumentHidden = (): boolean => typeof document !== "undefined" && document.hidden;

function clearModelsPollTimer(): void {
  if (modelsPollTimer !== null) {
    clearTimeout(modelsPollTimer);
    modelsPollTimer = null;
  }
}

function scheduleModelsPoll(generation: number): void {
  if (generation !== modelsPollGeneration || modelsViewers.get() <= 0 || isDocumentHidden()) return;
  clearModelsPollTimer();
  modelsPollTimer = setTimeout(() => {
    modelsPollTimer = null;
    void runModelsPoll(generation);
  }, MODELS_POLL_INTERVAL_MS);
}

async function runModelsPoll(generation: number): Promise<void> {
  if (generation !== modelsPollGeneration || modelsViewers.get() <= 0 || isDocumentHidden()) return;
  if (!modelsInFlight) {
    await refreshModels(false);
  }
  scheduleModelsPoll(generation);
}

function onModelsVisibilityChange(): void {
  if (isDocumentHidden()) {
    modelsPollGeneration += 1;
    clearModelsPollTimer();
    return;
  }
  if (modelsViewers.get() > 0) {
    const generation = ++modelsPollGeneration;
    clearModelsPollTimer();
    void runModelsPoll(generation);
  }
}

function startModelsPolling(): void {
  if (typeof document !== "undefined" && !modelsVisibilityListening) {
    document.addEventListener("visibilitychange", onModelsVisibilityChange);
    modelsVisibilityListening = true;
  }
  const generation = ++modelsPollGeneration;
  clearModelsPollTimer();
  if (!isDocumentHidden()) {
    void runModelsPoll(generation);
  }
}

function stopModelsPolling(): void {
  modelsPollGeneration += 1;
  clearModelsPollTimer();
  if (typeof document !== "undefined" && modelsVisibilityListening) {
    document.removeEventListener("visibilitychange", onModelsVisibilityChange);
    modelsVisibilityListening = false;
  }
  cancelModelsRefresh();
}

export const modelsViewerCount = (): number => modelsViewers.get();

export const subscribeModelsViewers = (listener: () => void): (() => void) => modelsViewers.subscribe(listener);

/** Keeps the model list fresh while any view is mounted and visible; stops all timers when hidden or unmounted. */
export function useModelsSlot(): Slot<ModelsResponse> {
  useEffect(() => {
    const previous = modelsViewers.get();
    modelsViewers.set(previous + 1);
    if (previous === 0) startModelsPolling();
    return () => {
      const next = Math.max(0, modelsViewers.get() - 1);
      modelsViewers.set(next);
      if (next === 0) stopModelsPolling();
    };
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
  enginesStore.set({
    ...previous,
    loading: previous.data === null,
    error: previous.data === null ? null : previous.error,
  });
  const result = await enginesRequest.run(
    async () => {
      if (refresh || previous.error !== null) await cacheInvalidate(["engines", "list"]);
      return cacheLoad<EnginesResponse>(
        refresh ? ["engines", "list", "refresh"] : ["engines", "list"],
        apiPath("/engines"),
        refresh ? { refresh: 1 } : undefined,
      );
    },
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
