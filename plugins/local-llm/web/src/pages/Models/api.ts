import { apiPath } from "../../api/plugin";
import { cacheInvalidate, cacheLoad } from "../../cache/host";
import type { ModelsResponse } from "../../types/dto";

export type ModelsRescanResponse = ModelsResponse & {
  refreshing?: boolean;
  rescan?: { state?: string; error?: string | null };
};

export const rescanModels = () =>
  cacheLoad<ModelsRescanResponse>(["models", "refresh"], apiPath("/models"), { refresh: 1 });

export const fetchModelsSnapshot = async () => {
  await cacheInvalidate(["models"]);
  return cacheLoad<ModelsRescanResponse>(["models"], apiPath("/models"));
};

export const fetchModelTokHistory = (nameKey: string) =>
  cacheLoad<{ series: Record<string, Array<{ ts: number; tok_s: number }>> }>(
    ["models", "tok-history", nameKey],
    apiPath("/history/models"),
    { names: nameKey },
  );
