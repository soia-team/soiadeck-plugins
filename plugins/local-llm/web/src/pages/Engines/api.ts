import { apiPath, runOperation } from "../../api/plugin";
import type { SettingsResponse } from "@soiadeck/client-sdk-ts/types";
import { cacheInvalidate, cacheLoad } from "../../cache/host";
import { platform } from "../../state/platform";
import type { BaseEnvResponse, EngineOpResult, EnginePlan, VenvCreateResult } from "../../types/dto";

export const fetchBaseEnv = () => cacheLoad<BaseEnvResponse>(["engines", "base"], apiPath("/engines/base"));

export const fetchEnginePlan = (name: string, action: "install" | "uninstall") =>
  cacheLoad<EnginePlan>(["engines", "plan", name, action], apiPath("/engines/plan"), { name, action });

export const runEngineOp = async (action: "install" | "uninstall", name: string, headers: Record<string, string>) => {
  const result = await runOperation<EngineOpResult>(`/engines/${action}`, { name }, headers);
  await cacheInvalidate(["engines"]);
  return result;
};

export const runEngineVenv = async (path: string, headers: Record<string, string>) => {
  const result = await runOperation<VenvCreateResult>("/engines/venv", path ? { path } : {}, headers);
  await cacheInvalidate(["engines"]);
  return result;
};

export const fetchSettingsPorts = async () =>
  (await platform().readModelSettings()) as unknown as SettingsResponse;

/** Proposes the change; the Host asks the user before it writes anything. */
export const savePorts = async (ports: Record<string, number>, expectedVersion: number) => {
  const outcome = await platform().requestWrite({ action: "ports", ports, expectedVersion });
  if (outcome.status === "done") await cacheInvalidate(["engines"]);
  return outcome;
};
