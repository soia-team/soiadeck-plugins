import { generationBody } from "@soiadeck/client-sdk-ts/host-action";
import type { RouterBindings } from "@soiadeck/client-sdk-ts/types";
import { cacheInvalidate } from "../cache/host";
import { runOperation, send } from "./plugin";

export type GatewayAction = "start" | "stop" | "restart";

export interface GatewayActionResult {
  ok?: boolean;
  note?: string | null;
  note_code?: string | null;
  note_args?: Record<string, string | number> | null;
  pid?: number | null;
}

export const rebindGateway = () => send<{ bindings?: RouterBindings }>("/gateway/rebind");

export const gatewayAction = async (
  action: GatewayAction,
  generation: string | null | undefined,
  headers: Record<string, string>,
) => {
  try {
    return await runOperation<GatewayActionResult>(`/gateway/${action}`, generationBody(generation), headers);
  } finally {
    await cacheInvalidate(["gateway"]);
  }
};
