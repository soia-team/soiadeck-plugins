import { useEffect, useMemo, useRef } from "react";
import { createStore, useStore } from "@soiadeck/cache-core-ts";
import { ApiError } from "@soiadeck/client-sdk-ts";
import type { Machine, RouterInfo, SettingsResponse } from "@soiadeck/client-sdk-ts/types";
import { apiPath } from "../api/plugin";
import { cacheInvalidate, cacheLoad } from "./store";

export type PlatformSlotName = "machine" | "settings" | "router";

export interface PlatformSlotSnapshot<T = unknown> {
  readonly data: T | null;
  readonly error: string | null;
  readonly loading: boolean;
  readonly updatedAt: number | null;
}

export interface PlatformSlotSubscribeOptions {
  readonly live?: boolean;
}

export interface PlatformSlotsPort {
  readonly read: <T = unknown>(slot: PlatformSlotName) => PlatformSlotSnapshot<T>;
  readonly subscribe: (
    slot: PlatformSlotName,
    listener: () => void,
    options?: PlatformSlotSubscribeOptions,
  ) => () => void;
  readonly refresh: (slot: PlatformSlotName) => Promise<void>;
}

type PlatformSlotDataMap = {
  machine: Machine;
  settings: SettingsResponse;
  router: RouterInfo;
};

let platformSlotsPort: PlatformSlotsPort | null = null;

export function bindPlatformSlots(port: PlatformSlotsPort | null): void {
  platformSlotsPort = port;
}

const routerStore = createStore<PlatformSlotSnapshot<RouterInfo>>({
  data: null,
  error: null,
  loading: true,
  updatedAt: null,
});

/** The gateway belongs to this plugin, so its snapshot is read from the plugin, not from the Host. */
async function refreshRouter(): Promise<void> {
  const previous = routerStore.get();
  if (previous.data === null) {
    routerStore.set({ ...previous, loading: true, error: null });
  }
  try {
    await cacheInvalidate(["gateway"]);
    const data = await cacheLoad<RouterInfo>(["gateway"], apiPath("/gateway"));
    routerStore.set({ data, error: null, loading: false, updatedAt: Date.now() });
  } catch (error) {
    const message = error instanceof ApiError && error.code ? error.code : (error as Error).message;
    routerStore.set({ ...routerStore.get(), error: message, loading: false });
  }
}

const routerPort: Pick<PlatformSlotsPort, "read" | "subscribe" | "refresh"> = {
  read: <T>() => routerStore.get() as PlatformSlotSnapshot<T>,
  subscribe: (_slot, listener) => routerStore.subscribe(listener),
  refresh: refreshRouter,
};

function portFor(slot: PlatformSlotName): PlatformSlotsPort {
  if (slot === "router") return routerPort;
  if (!platformSlotsPort) {
    throw new Error("Plugin host platformSlots port is not injected before use");
  }
  return platformSlotsPort;
}

export function refreshPlatformSlot(slot: PlatformSlotName): Promise<void> {
  return portFor(slot).refresh(slot);
}

export function usePlatformSlot<K extends PlatformSlotName>(
  slot: K,
  options?: PlatformSlotSubscribeOptions,
): PlatformSlotSnapshot<PlatformSlotDataMap[K]> {
  const port = portFor(slot);
  const live = options?.live;
  const store = useMemo(
    () => ({
      getSnapshot: () => port.read<PlatformSlotDataMap[K]>(slot),
      subscribe: (listener: () => void) => port.subscribe(slot, listener, live === undefined ? undefined : { live }),
    }),
    [port, slot, live],
  );
  return useStore(store);
}

export function useLazyPlatformSlot<K extends PlatformSlotName>(slot: K): PlatformSlotSnapshot<PlatformSlotDataMap[K]> {
  const snap = usePlatformSlot(slot);
  const once = useRef(false);
  useEffect(() => {
    if (once.current) return;
    once.current = true;
    void refreshPlatformSlot(slot);
  }, [slot]);
  return snap;
}
