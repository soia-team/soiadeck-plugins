import { ApiError } from "@soiadeck/client-sdk-ts";
import { hostActionMessage } from "@soiadeck/client-sdk-ts/host-action";
import catalog from "../i18n/domains/sentences/en-US.json";
import type { MessageKey } from "../i18n/generated/messages.js";
import type { PluginT } from "../i18n";

export type SentenceArgs = Record<string, string | number>;

/** The plugin returns sentences as a code plus arguments; `fallback` is its own English text. */
export function sentence(
  t: PluginT,
  code: string | null | undefined,
  args: SentenceArgs | null | undefined,
  fallback: string,
): string {
  const key = `local-llm.sentence.${code}`;
  return code && key in catalog.messages ? t(key as MessageKey, args ?? undefined) : fallback;
}

/** What a failed action is told as: the reason if it has words, then the code, then the concrete detail. */
export function failureText(error: unknown, t: PluginT): string {
  const fallback = hostActionMessage(error, (error as Error).message) ?? "";
  if (!(error instanceof ApiError)) return fallback;
  const details = (error.details ?? {}) as SentenceArgs;
  const reason = typeof details.reason === "string" ? details.reason : null;
  const text = sentence(t, reason, details, "") || sentence(t, error.code, details, fallback);
  const { model, folder, detail } = details;
  if (typeof model === "string" && typeof folder === "string") {
    return `${text} ${t("local-llm.sentence.trust.blocked_by", { model, folder })}`;
  }
  const opResult = (error as { operation?: { result?: { reason?: unknown; output?: unknown } | null } }).operation?.result;
  const rawDetail =
    typeof detail === "string" && detail.trim()
      ? detail.trim()
      : typeof opResult?.reason === "string" && opResult.reason.trim()
        ? opResult.reason.trim()
        : typeof opResult?.output === "string" && opResult.output.trim()
          ? opResult.output.trim().split("\n").pop()?.trim() ?? ""
          : "";
  if (rawDetail && !text.includes(rawDetail)) {
    return `${text} ${rawDetail}`;
  }
  return text;
}

/** Replaces every `x` that comes with `x_code` in a reply, keeping the codes for more specific wording. */
export function localizeSentences<T>(value: T, t: PluginT): T {
  if (Array.isArray(value)) return value.map((item) => localizeSentences(item as unknown, t)) as T;
  if (!value || typeof value !== "object") return value;
  const source = value as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  for (const [name, item] of Object.entries(source)) {
    const code = source[`${name}_code`];
    out[name] =
      typeof item === "string" && typeof code === "string"
        ? sentence(t, code, source[`${name}_args`] as SentenceArgs | undefined, item)
        : localizeSentences(item, t);
  }
  return out as T;
}
