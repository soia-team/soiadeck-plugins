import { translatePlugin } from "@soiadeck/i18n-ts/catalog";
import { MESSAGES } from "../../i18n/index.js";
import type { ModelHistoryData, ModelHistoryResponse } from "./types";

export type HistoryPayload =
  | { kind: "pending" }
  | { kind: "unavailable"; message: string }
  | { kind: "data"; data: ModelHistoryData };

export const HISTORY_INCOMPLETE = "local-llm.detail.error.history-incomplete";

const isRecord = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null;

function hasHistoryShape(v: unknown): v is ModelHistoryData {
  if (!isRecord(v)) return false;
  return (
    Array.isArray(v.points) &&
    Array.isArray(v.sessions) &&
    Array.isArray(v.tests) &&
    Array.isArray(v.daily) &&
    Array.isArray(v.events) &&
    isRecord(v.test_stats)
  );
}

export function readHistoryPayload(raw: ModelHistoryResponse | null | undefined): HistoryPayload {
  if (raw == null) return { kind: "pending" };
  if (isRecord(raw)) {
    const err = raw.error;
    if (typeof err === "string" && err) return { kind: "unavailable", message: err };
  }
  return hasHistoryShape(raw) ? { kind: "data", data: raw } : { kind: "unavailable", message: HISTORY_INCOMPLETE };
}

export function historyNoticeText(payload: HistoryPayload): string | null {
  return payload.kind === "unavailable" ? payload.message : null;
}

/** Only project the registered local-llm history code into ErrorView. Other
 * legacy payload text stays on its existing notice path. */
export function historyErrorCode(payload: HistoryPayload): string | null {
  return payload.kind === "unavailable" && payload.message === "provider.history.read_unavailable"
    ? payload.message
    : null;
}

export type BindingLookup =
  | { kind: "unknown" }
  | { kind: "error"; message: string }
  | { kind: "missing" }
  | { kind: "bound"; port: number | null }
  | { kind: "unbound"; reason: string | null };

export interface BindingPayload {
  rows?: unknown;
  error?: unknown;
}

const currentLocale = () => (typeof document !== "undefined" && document.documentElement.lang) || "en-US";

export function lookupGatewayBinding(
  bind: BindingPayload | null | undefined,
  key: { config?: string | null; path?: string | null },
): BindingLookup {
  if (!bind) return { kind: "unknown" };
  const rawError = bind.error;
  const err =
    typeof rawError === "string" && rawError
      ? rawError
      : rawError && typeof rawError === "object"
        ? String(
            (rawError as { message?: unknown; code?: unknown }).message || (rawError as { code?: unknown }).code || "",
          )
        : null;
  if (err) return { kind: "error", message: err };
  if (!Array.isArray(bind.rows)) {
    return {
      kind: "error",
      message: translatePlugin(MESSAGES, "local-llm.detail.error.binding-incomplete", currentLocale()),
    };
  }
  const me = bind.rows.find((r) => {
    if (typeof r !== "object" || r === null) return false;
    const row = r as { config?: unknown; model?: unknown };
    return Boolean(key.config && row.config === key.config) || Boolean(key.path && row.model === key.path);
  }) as { bound?: unknown; port?: unknown; reason?: unknown } | undefined;
  if (!me) return { kind: "missing" };
  return me.bound
    ? { kind: "bound", port: typeof me.port === "number" ? me.port : null }
    : { kind: "unbound", reason: typeof me.reason === "string" ? me.reason : null };
}
