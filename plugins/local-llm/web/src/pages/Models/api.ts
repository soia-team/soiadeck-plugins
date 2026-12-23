import { cacheInvalidate, cacheLoad } from "../../cache/host";
import type { ModelsResponse } from "../../types/dto";

export type ModelsRescanResponse = ModelsResponse & {
  refreshing?: boolean;
  rescan?: { state?: string; error?: string | null };
};

export const rescanModels = () => cacheLoad<ModelsRescanResponse>(["models", "refresh"], "/api/models", { refresh: 1 });

export const fetchModelsSnapshot = async () => {
  await cacheInvalidate(["models"]);
  return cacheLoad<ModelsRescanResponse>(["models"], "/api/models");
};

export const fetchModelTokHistory = (nameKey: string) =>
  cacheLoad<{ series: Record<string, Array<{ ts: number; tok_s: number }>> }>(
    ["models", "tok-history", nameKey],
    "/api/history/models",
    { names: nameKey },
  );
