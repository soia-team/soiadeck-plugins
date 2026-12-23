import { useEffect, useMemo, useRef } from "react";
import { useStore } from "@soiadeck/cache-core-ts";
import type { Machine, RouterInfo, SettingsResponse } from "@soiadeck/client-sdk-ts/types";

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

function requirePlatformSlots(): PlatformSlotsPort {
  if (!platformSlotsPort) {
    throw new Error("Plugin host platformSlots port is not injected before use");
  }
  return platformSlotsPort;
}

export function refreshPlatformSlot(slot: PlatformSlotName): Promise<void> {
  return requirePlatformSlots().refresh(slot);
}

export function usePlatformSlot<K extends PlatformSlotName>(
  slot: K,
  options?: PlatformSlotSubscribeOptions,
): PlatformSlotSnapshot<PlatformSlotDataMap[K]> {
  const port = requirePlatformSlots();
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
