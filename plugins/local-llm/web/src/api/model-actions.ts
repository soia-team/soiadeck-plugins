import { post } from "@soiadeck/client-sdk-ts";
import { generationBody, type HostActionAck } from "@soiadeck/client-sdk-ts/host-action";
import { cacheInvalidate } from "../cache/host";
import type { Model } from "../types/dto";

export interface ModelTestResult {
  ok?: boolean;
  error?: string;
  latency_ms?: number;
  ttft_ms?: number;
  tok_s?: number;
  reply_excerpt?: string;
}

export const testModel = async (config: string, headers: Record<string, string>) => {
  const result = await post<ModelTestResult>(
    `/api/model-test?config=${encodeURIComponent(config)}`,
    undefined,
    headers,
  );
  await cacheInvalidate(["models"]);
  return result;
};

export const startModel = async (config: string, headers: Record<string, string>) => {
  const result = await post<{ output?: string } & HostActionAck>(
    `/api/start?config=${encodeURIComponent(config)}`,
    undefined,
    headers,
  );
  await cacheInvalidate(["models"]);
  return result;
};

export const stopModel = async (
  config: string,
  generation: string | null | undefined,
  headers: Record<string, string>,
) => {
  const result = await post<{ output?: string } & HostActionAck>(
    `/api/stop?config=${encodeURIComponent(config)}`,
    generationBody(generation),
    headers,
  );
  await cacheInvalidate(["models"]);
  return result;
};

export interface TrustRemoteCodeResult {
  ok?: boolean;
  name?: string;
  trust_remote_code?: boolean;
  audit_seq?: number | null;
  model?: Model;
}

export const setModelTrustRemoteCode = async (
  body: { name: string; enabled: boolean; high_risk_confirmed: boolean },
  headers: Record<string, string>,
) => {
  const result = await post<TrustRemoteCodeResult>("/api/models/trust-remote-code", body, headers);
  await cacheInvalidate(["models"]);
  return result;
};

export const uninstallModel = async (name: string, headers: Record<string, string>) => {
  const result = await post<
    {
      name?: string;
      path?: string;
      freed?: string;
      refreshed?: boolean;
    } & HostActionAck
  >(`/api/market/uninstall?name=${encodeURIComponent(name)}`, {}, headers);
  await cacheInvalidate(["models"]);
  return result;
};
