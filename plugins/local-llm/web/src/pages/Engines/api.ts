import { post, qs } from "@soiadeck/client-sdk-ts";
import type { HostActionAck } from "@soiadeck/client-sdk-ts/host-action";
import type { SettingsResponse } from "@soiadeck/client-sdk-ts/types";
import { cacheInvalidate, cacheLoad } from "../../cache/host";
import type { BaseEnvResponse, EngineOpResult, EnginePlan, VenvCreateResult } from "../../types/dto";

export interface SettingsPortsAck {
  ok: true;
  version: number;
  replayed: boolean;
}

export const fetchBaseEnv = () => cacheLoad<BaseEnvResponse>(["engines", "base"], "/api/engines/base");

export const fetchEnginePlan = (name: string, action: "install" | "uninstall") =>
  cacheLoad<EnginePlan>(["engines", "plan", name, action], "/api/engines/plan", { name, action });

export const runEngineOp = async (action: "install" | "uninstall", name: string, headers: Record<string, string>) => {
  const result = await post<EngineOpResult & HostActionAck>(
    `/api/engines/${action}${qs({ name })}`,
    undefined,
    headers,
  );
  await cacheInvalidate(["engines"]);
  return result;
};

export const runEngineVenv = async (path: string, headers: Record<string, string>) => {
  const result = await post<VenvCreateResult & HostActionAck>(`/api/engines/venv${qs({ path })}`, undefined, headers);
  await cacheInvalidate(["engines"]);
  return result;
};

export const fetchSettingsPorts = () => cacheLoad<SettingsResponse>(["settings", "ports"], "/api/settings");

export const savePorts = async (ports: Record<string, number>, expectedVersion: number, idempotencyKey: string) => {
  const ack = await post<SettingsPortsAck>(
    "/api/settings/ports",
    { ports, expected_version: expectedVersion },
    { "Idempotency-Key": idempotencyKey },
  );
  await cacheInvalidate(["settings", "ports"]);
  await cacheInvalidate(["engines"]);
  return ack;
};
