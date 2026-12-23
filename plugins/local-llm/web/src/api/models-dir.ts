import { platform } from "../state/platform";
import type { ModelsDirInfo } from "../types/dto";

export const fetchModelsDirInfo = async (probe?: string) =>
  (await platform().readModelsDir(probe)) as unknown as ModelsDirInfo;

/** Proposes the change; the Host asks the user before it writes anything. */
export const saveModelsDir = (dirs: string[], expectedVersion: number) =>
  platform().requestWrite({ action: "models-dir", dirs, expectedVersion });
