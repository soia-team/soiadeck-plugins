import { ApiError, resolveErrorCode } from "@soiadeck/client-sdk-ts";
import { cacheLoad, pluginCache } from "../../cache/host.js";
import type { NetAppHistory, NetAppsResponse, NetworkHistoryResponse, ProbeResponse } from "./types";

type NetworkHistoryError = { error: string };

export function asNetworkError(error: unknown): unknown {
  if (error && typeof error === "object" && "code" in error) {
    const rec = error as { code?: unknown; message_key?: unknown; message?: unknown };
    const code = typeof rec.code === "string" && rec.code ? rec.code : undefined;
    const messageKey = typeof rec.message_key === "string" && rec.message_key ? rec.message_key : undefined;
    const message = typeof rec.message === "string" && rec.message ? rec.message : (code ?? "request.failed");
    return new ApiError(message, undefined, code, undefined, { message_key: messageKey });
  }
  if (typeof error !== "string") return error;
  const entry = resolveErrorCode(error);
  return entry.message_key?.startsWith("local-network.error.") ? new ApiError(error, 200, error) : new Error(error);
}

export const fetchNetworkApps = async (refresh = false): Promise<NetAppsResponse> => {
  const body = await cacheLoad<NetAppsResponse>(
    refresh ? ["network", "apps", "refresh"] : ["network", "apps"],
    "/api/plugins/local-network/network/apps",
    refresh ? { refresh: 1 } : undefined,
  );

  if (body.error && !body.day) throw asNetworkError(body.error);
  return body;
};

export const fetchNetworkAppsHistory = (days = 7) =>
  cacheLoad<NetAppHistory>(["network", "apps-history", days], "/api/plugins/local-network/network/apps/history", { days });

export const fetchNetworkHistory = async (hours: number): Promise<NetworkHistoryResponse> => {
  const body = await cacheLoad<NetworkHistoryResponse | NetworkHistoryError>(
    ["network", "history", hours],
    "/api/plugins/local-network/history/network",
    { hours },
  );
  if ("error" in body && body.error) throw asNetworkError(body.error);
  if ("error" in body) throw new Error("network_history_unavailable");
  return body;
};

export const probeNetwork = () => cacheLoad<ProbeResponse>(["network", "probe"], "/api/plugins/local-network/network/probe");

export function peekCachedProbe(): ProbeResponse | null {
  try {
    const hit = pluginCache().peek?.(["network", "probe"]);
    return hit?.status === "hit" && hit.value ? (hit.value as unknown as ProbeResponse) : null;
  } catch {
    return null;
  }
}

export async function readCachedProbe(): Promise<ProbeResponse | null> {
  try {
    const hit = await pluginCache().read(["network", "probe"]);
    return hit.status === "hit" && hit.value ? (hit.value as unknown as ProbeResponse) : null;
  } catch {
    return null;
  }
}
