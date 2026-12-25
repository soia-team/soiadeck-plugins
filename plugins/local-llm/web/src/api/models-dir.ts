import { cacheInvalidate, cacheLoad } from "../cache/host";
import { platform } from "../state/platform";
import type { ModelsDirInfo } from "../types/dto";
import { apiPath } from "./plugin";

export const fetchModelsDirInfo = async (probe?: string) =>
  (await platform().readModelsDir(probe)) as unknown as ModelsDirInfo;

/** Proposes the change; the Host asks the user before it writes anything. */
export const saveModelsDir = async (dirs: string[], expectedVersion: number) => {
  const outcome = await platform().requestWrite({ action: "models-dir", dirs, expectedVersion });
  if (outcome.status === "done") {
    await cacheInvalidate(["models"]);
    await cacheLoad(["models", "refresh"], apiPath("/models"), { refresh: 1 });
  }
  return outcome;
};
