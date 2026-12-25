import { createStore, useStore } from "@soiadeck/cache-core-ts";
import type { SettingsResponse } from "@soiadeck/client-sdk-ts/types";
import { useEffect } from "react";
import { apiPath } from "../api/plugin";
import { cacheInvalidate, cacheLoad } from "./store";

export type ServiceRow = SettingsResponse["services"][number];

const servicesStore = createStore<{ data: ServiceRow[] | null; error: string | null; loading: boolean }>({
  data: null,
  error: null,
  loading: true,
});

export async function refreshServices(): Promise<void> {
  const previous = servicesStore.get();
  if (previous.data === null) {
    servicesStore.set({ ...previous, loading: true, error: null });
  }
  try {
    await cacheInvalidate(["services"]);
    const reply = await cacheLoad<{ services: ServiceRow[] }>(["services"], apiPath("/services"));
    servicesStore.set({ data: reply.services, error: null, loading: false });
  } catch (error) {
    servicesStore.set({ ...servicesStore.get(), error: (error as Error).message, loading: false });
  }
}

export function useServices() {
  useEffect(() => {
    void refreshServices();
  }, []);
  return useStore(servicesStore);
}
