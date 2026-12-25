import type { Model, ModelsResponse } from "../../types/dto";

export function modelRows(data: ModelsResponse | null | undefined): Model[] {
  return Array.isArray(data?.models) ? data.models : [];
}

export function pickChatModel(data: ModelsResponse | null | undefined, config: string): Model | undefined {
  return modelRows(data).find((m) => m?.config === config);
}
