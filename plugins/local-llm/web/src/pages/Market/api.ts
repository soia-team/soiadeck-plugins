/**
 * Model market API layer: all reads go through host.cache against local `/api/market/*` endpoints,
 * and mutations use SDK `post` with cache invalidation for market and installed model lists.
 */
import { post, qs } from "@soiadeck/client-sdk-ts";
import type { HostActionAck } from "@soiadeck/client-sdk-ts/host-action";
import { cacheInvalidate, cacheLoad, type CacheQuery } from "../../cache/host";
import type {
  MarketMachine,
  MarketModelDetail,
  MarketSearchResponse,
  MarketSort,
  MarketSourceId,
  MarketTask,
  MarketTaskOptionsResponse,
  MarketTasksResponse,
} from "../../types/dto";

export const fetchMarketMachine = () => cacheLoad<MarketMachine>(["market", "machine"], "/api/market/machine");

export const fetchTaskOptions = () =>
  cacheLoad<MarketTaskOptionsResponse>(["market", "tasks-list"], "/api/market/tasks-list");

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
    "/api/market/search",
    compactQuery(params),
  );

export const fetchMarketTasks = () => cacheLoad<MarketTasksResponse>(["market", "tasks"], "/api/market/tasks");

export const installMarketModel = async (
  id: string,
  source: MarketSourceId,
  dir: string,
  headers: Record<string, string>,
) => {
  const result = await post<MarketTask & HostActionAck>(
    `/api/market/install${qs({ id, source, dir })}`,
    undefined,
    headers,
  );
  await cacheInvalidate(["market"]);
  await cacheInvalidate(["models"]);
  return result;
};

export const fetchMarketModelDetail = (id: string, source: MarketSourceId | string) =>
  cacheLoad<MarketModelDetail>(["market", "model", id, source], "/api/market/model", { id, source });

/** Shared cache key with `fetchMarketModelDetail` so GGUF header probes are reused across dialog and detail page. */
export const fetchMarketModelDetailSlow = (id: string, source: string) =>
  cacheLoad<MarketModelDetail>(["market", "model", id, source], "/api/market/model", { id, source });

export const uninstallMarketModel = async (name: string, headers: Record<string, string>) => {
  const result = await post<{ freed?: string } & HostActionAck>(
    `/api/market/uninstall${qs({ name })}`,
    undefined,
    headers,
  );
  await cacheInvalidate(["market"]);
  await cacheInvalidate(["models"]);
  return result;
};

export const cancelMarketTask = async (taskId: string, headers: Record<string, string>) => {
  const result = await post<HostActionAck>(`/api/market/cancel${qs({ task: taskId })}`, undefined, headers);
  await cacheInvalidate(["market"]);
  return result;
};
