/**
 * Model market API layer: all reads go through host.cache against the plugin's `/market/*` endpoints,
 * and mutations invalidate the market and installed model lists.
 */
import { apiPath, runOperation, send, type OperationAccepted } from "../../api/plugin";
import { cacheInvalidate, cacheLoad, type CacheQuery } from "../../cache/host";
import type {
  MarketMachine,
  MarketModelDetail,
  MarketSearchResponse,
  MarketSort,
  MarketSourceId,
  MarketTaskOptionsResponse,
  MarketTasksResponse,
} from "../../types/dto";

export const fetchMarketMachine = () => cacheLoad<MarketMachine>(["market", "machine"], apiPath("/market/machine"));

export const fetchTaskOptions = () =>
  cacheLoad<MarketTaskOptionsResponse>(["market", "tasks-list"], apiPath("/market/tasks-list"));

export interface MarketSearchParams {
  q: string;
  source: "all" | MarketSourceId;
  fmt: "all" | "mlx" | "gguf";
  task: string;
  quant: string;
  fit: string;
  sort: MarketSort;
  page: number;
  limit: number;
  [key: string]: string | number | boolean | undefined;
}

function compactQuery(params: MarketSearchParams): CacheQuery {
  const query: Record<string, string | number | boolean> = {};
  for (const [name, value] of Object.entries(params)) {
    if (value === undefined || value === "") continue;
    query[name] = value;
  }
  return query;
}

export const searchMarket = (params: MarketSearchParams) =>
  cacheLoad<MarketSearchResponse>(
    [
      "market",
      "search",
      params.q,
      params.source,
      params.fmt,
      params.task,
      params.quant,
      params.fit,
      params.sort,
      params.page,
      params.limit,
    ],
    apiPath("/market/search"),
    compactQuery(params),
  );

export const fetchMarketTasks = () => cacheLoad<MarketTasksResponse>(["market", "tasks"], apiPath("/market/tasks"));

/** The download is followed through `/market/tasks`, so this returns as soon as it is accepted. */
export const installMarketModel = async (
  id: string,
  source: MarketSourceId,
  dir: string,
  headers: Record<string, string>,
) => {
  const result = await send<OperationAccepted>("/market/install", { id, source, dir }, headers);
  await cacheInvalidate(["market"]);
  await cacheInvalidate(["models"]);
  return result;
};

export const fetchMarketModelDetail = (id: string, source: MarketSourceId | string) =>
  cacheLoad<MarketModelDetail>(["market", "model", id, source], apiPath("/market/model"), { id, source });

/** Shared cache key with `fetchMarketModelDetail` so GGUF header probes are reused across dialog and detail page. */
export const fetchMarketModelDetailSlow = (id: string, source: string) =>
  cacheLoad<MarketModelDetail>(["market", "model", id, source], apiPath("/market/model"), { id, source });

export const uninstallMarketModel = async (name: string, headers: Record<string, string>) => {
  const result = await runOperation<{ freed?: string }>("/market/uninstall", { name }, headers);
  await cacheInvalidate(["market"]);
  await cacheInvalidate(["models"]);
  return result;
};

export const cancelMarketTask = async (taskId: string, headers: Record<string, string>) => {
  const result = await send<{ task_id: string; state: string }>("/market/cancel", { task_id: taskId }, headers);
  await cacheInvalidate(["market"]);
  return result;
};
