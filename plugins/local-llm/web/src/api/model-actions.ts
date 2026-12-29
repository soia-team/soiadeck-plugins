import { generationBody } from "@soiadeck/client-sdk-ts/host-action";
import { cacheInvalidate } from "../cache/host";
import type { Model } from "../types/dto";
import { runOperation, send, type OperationAccepted } from "./plugin";

export interface ModelTestResult {
  ok?: boolean;
  error?: string | null;
  error_code?: string | null;
  error_args?: Record<string, string | number> | null;
  latency_ms?: number;
  ttft_ms?: number;
  tok_s?: number;
  reply_excerpt?: string;
}

/** A process the plugin did not stop, with why. */
export interface NotStopped {
  name: string | null;
  port: number | null;
  pid: number | null;
  reason: "not_owned" | "still_running" | "unclear";
}

export interface ModelActionResult {
  output?: string;
  port?: number | null;
  reassigned_from_port?: number | null;
  reason?: string | null;
  log_file?: string | null;
  stopped_models?: string[];
  not_stopped?: NotStopped[];
}

export const testModel = async (config: string, headers: Record<string, string>) => {
  const result = await runOperation<ModelTestResult>("/models/test", { config }, headers);
  await cacheInvalidate(["models"]);
  return result;
};

export const submitStartModel = async (
  config: string,
  acknowledged: readonly string[],
  headers: Record<string, string>,
  options?: { reassignPort?: boolean },
): Promise<OperationAccepted> => {
  const body: Record<string, unknown> = { config, acknowledged_models: acknowledged };
  if (options?.reassignPort) body.reassign_port = true;
  return send<OperationAccepted>("/models/start", body, headers);
};

export const submitStopModel = async (
  config: string,
  generation: string | null | undefined,
  acknowledged: readonly string[],
  headers: Record<string, string>,
): Promise<OperationAccepted> =>
  send<OperationAccepted>(
    "/models/stop",
    { config, ...generationBody(generation), acknowledged_models: acknowledged },
    headers,
  );

/** `acknowledged` names the other models the user agreed to stop with this one. */
export const startModel = async (
  config: string,
  acknowledged: readonly string[],
  headers: Record<string, string>,
  options?: { reassignPort?: boolean },
) => {
  const body: Record<string, unknown> = { config, acknowledged_models: acknowledged };
  if (options?.reassignPort) body.reassign_port = true;
  try {
    return await runOperation<ModelActionResult>("/models/start", body, headers);
  } finally {
    await cacheInvalidate(["models"]);
  }
};

export const stopModel = async (
  config: string,
  generation: string | null | undefined,
  acknowledged: readonly string[],
  headers: Record<string, string>,
) => {
  try {
    return await runOperation<ModelActionResult>(
      "/models/stop",
      { config, ...generationBody(generation), acknowledged_models: acknowledged },
      headers,
    );
  } finally {
    await cacheInvalidate(["models"]);
  }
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
  const result = await send<TrustRemoteCodeResult>("/models/trust-remote-code", body, headers);
  await cacheInvalidate(["models"]);
  return result;
};

export const uninstallModel = async (name: string, headers: Record<string, string>) => {
  const result = await runOperation<{ name?: string; path?: string; freed?: string; refreshed?: boolean }>(
    "/market/uninstall",
    { name },
    headers,
  );
  await cacheInvalidate(["models"]);
  return result;
};
