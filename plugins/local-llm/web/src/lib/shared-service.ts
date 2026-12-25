import { ApiError } from "@soiadeck/client-sdk-ts";
import type { PluginT } from "../i18n";
import { sentence } from "./sentence";

/** Who else is on a model's port, as the plugin reports it before a start or stop. */
export interface ModelService {
  port: number | null;
  /** null when it cannot be determined. */
  shared: boolean | null;
  shared_process?: boolean | null;
  other_models: Array<{ name: string }>;
  unknown_process: boolean;
}

export type ServiceActionKind = "start" | "stop";

export interface ServiceConfirm {
  name: string;
  kind: ServiceActionKind;
  others: string[];
  port?: number | null;
  conflictKind?: "port_conflict" | "shared_service";
  canReassignPort?: boolean;
}

export function sharedNames(service: ModelService | null | undefined): string[] {
  return service?.shared ? service.other_models.map((item) => item.name) : [];
}

/** Conflict payload sent when starting or stopping would affect another model. */
export function rejectedConflict(error: unknown): {
  others: string[];
  port: number | null;
  conflictKind: "port_conflict" | "shared_service";
  canReassignPort: boolean;
} | null {
  if (!(error instanceof ApiError)) return null;
  if (error.code !== "shared_service" && error.details?.reason !== "shared_service") return null;
  const raw = error.details?.other_models;
  const others = Array.isArray(raw) ? raw.map((item) => String((item as { name?: unknown }).name ?? "")) : [];
  const port = typeof error.details?.port === "number" ? error.details.port : null;
  const conflictKind = error.details?.conflict_kind === "port_conflict" ? "port_conflict" : "shared_service";
  const canReassignPort = error.details?.can_reassign_port === true;
  return { others, port, conflictKind, canReassignPort };
}

/** The newer list the plugin sends when the confirmed one no longer covers everything it would stop. */
export function rejectedNames(error: unknown): string[] | null {
  return rejectedConflict(error)?.others ?? null;
}

export function serviceNotice(
  t: PluginT,
  kind: ServiceActionKind,
  service: ModelService | null | undefined,
  others: readonly string[],
  opts?: { port?: number | null; conflictKind?: "port_conflict" | "shared_service" },
): string {
  const parts: string[] = [];
  if (others.length > 0) {
    const names = others.join(t("local-llm.common.list-separator"));
    const port = opts?.port ?? service?.port ?? "?";
    const code =
      kind === "stop"
        ? "service.stops_together"
        : opts?.conflictKind === "port_conflict"
          ? "service.port_conflict_choice"
          : "service.stops_first";
    parts.push(sentence(t, code, { port, names }, names));
  } else if (kind === "stop" && service?.shared === null) {
    parts.push(sentence(t, "service.stop_unknown", null, ""));
  }
  if (service?.unknown_process) parts.push(sentence(t, "service.unknown_process", null, ""));
  return parts.join(" ");
}
