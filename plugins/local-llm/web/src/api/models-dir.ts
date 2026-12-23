import { post } from "@soiadeck/client-sdk-ts";
import { cacheInvalidate, cacheLoad } from "../cache/host";
import type { ModelsDirInfo, ModelsDirSaveAck } from "../types/dto";

export const fetchModelsDirInfo = (probe?: string) =>
  cacheLoad<ModelsDirInfo>(
    ["settings", "models-dir", probe ?? "read"],
    "/api/settings/models-dir",
    probe ? { probe } : undefined,
  );

export const saveModelsDir = async (dirs: string[], expectedVersion: number, idempotencyKey: string) => {
  const ack = await post<ModelsDirSaveAck>(
    "/api/settings/models-dir",
    { dirs, expected_version: expectedVersion },
    { "Idempotency-Key": idempotencyKey },
  );
  await cacheInvalidate(["settings", "models-dir"]);
  await cacheInvalidate(["models"]);
  return ack;
};
