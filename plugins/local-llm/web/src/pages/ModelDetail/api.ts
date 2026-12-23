import { cacheLoad } from "../../cache/host";
import type { Model } from "../../types/dto";
import type { ModelHistoryResponse } from "./types";

export const fetchModelDetail = (name: string, force: boolean) =>
  cacheLoad<Model>(
    ["models", "detail", name, force ? "refresh" : "read"],
    "/api/models/detail",
    force ? { name, refresh: 1 } : { name },
  );

export const fetchModelHistory = (name: string, hours: number) =>
  cacheLoad<ModelHistoryResponse>(["models", "history", name, hours], "/api/history/model", {
    model: name,
    hours,
  });
