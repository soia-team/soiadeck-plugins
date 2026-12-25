import { ApiError } from "@soiadeck/client-sdk-ts";
import type { PluginT } from "../i18n";
import { sentence } from "./sentence";

/** Who else is on a model's port, as the plugin reports it before a start or stop. */
export interface ModelService {
  port: number | null;
  /** null when it cannot be determined. */
  shared: boolean | null;
  other_models: Array<{ name: string }>;
  unknown_process: boolean;
}

export type ServiceActionKind = "start" | "stop";

export interface ServiceConfirm {
  name: string;
  kind: ServiceActionKind;
  others: string[];
}

export function sharedNames(service: ModelService | null | undefined): string[] {
  return service?.shared ? service.other_models.map((item) => item.name) : [];
}

/** The newer list the plugin sends when the confirmed one no longer covers everything it would stop. */
export function rejectedNames(error: unknown): string[] | null {
  if (!(error instanceof ApiError)) return null;
  if (error.code !== "shared_service" && error.details?.reason !== "shared_service") return null;
  const others = error.details?.other_models;
  return Array.isArray(others) ? others.map((item) => String((item as { name?: unknown }).name ?? "")) : [];
}

export function serviceNotice(
  t: PluginT,
  kind: ServiceActionKind,
  service: ModelService | null | undefined,
  others: readonly string[],
): string {
  const parts: string[] = [];
  if (others.length > 0) {
    const code = kind === "stop" ? "service.stops_together" : "service.stops_first";
    const args = { port: service?.port ?? "?", names: others.join(t("local-llm.common.list-separator")) };
    parts.push(sentence(t, code, args, others.join(", ")));
  } else if (kind === "stop" && service?.shared === null) {
    parts.push(sentence(t, "service.stop_unknown", null, ""));
  }
  if (service?.unknown_process) parts.push(sentence(t, "service.unknown_process", null, ""));
  return parts.join(" ");
}
