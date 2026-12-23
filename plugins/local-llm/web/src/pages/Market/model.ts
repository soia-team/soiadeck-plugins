import { formatBytes } from "@soiadeck/ui-system-ts";
import type { Locale } from "@soiadeck/i18n-ts";
import { FIT_LABEL_KEYS, type FitToneKey } from "../../i18n/fit-labels";
import type { PluginT } from "../../i18n";
import type { MessageKey } from "../../i18n/generated/messages.js";
import type {
  MarketArch,
  MarketFit,
  MarketFitBasis,
  MarketFitCurve,
  MarketFitLabel,
  MarketFitPoint,
  MarketMachine,
  MarketModel,
  MarketModelDetail,
  MarketSort,
  MarketSourceId,
  MarketTaskOption,
} from "../../types/dto";

export type MarketModelWithAccess = MarketModel;
export type MarketModelDetailWithAccess = MarketModelDetail;
export type NoInstallReason = "gated" | "private" | null;

export function noInstallReason(m: { gated?: boolean | null; private?: boolean | null }): NoInstallReason {
  if (m.gated) return "gated";
  if (m.private) return "private";
  return null;
}

export function noInstallText(reason: NoInstallReason, t: PluginT): string | undefined {
  if (reason === "gated") return t("local-llm.market.no-install.gated");
  if (reason === "private") return t("local-llm.market.no-install.private");
  return undefined;
}

export type FitTone = "ok" | "fine" | "tight" | "over";

const FIT_TONE_BY_KEY: Record<FitToneKey, FitTone> = {
  "local-llm.install-dialog.fit.roomy": "ok",
  "local-llm.install-dialog.fit.ok": "fine",
  "local-llm.install-dialog.fit.tight": "tight",
  "local-llm.install-dialog.fit.over": "over",
};

const MARKET_FIT_KEY: Record<FitToneKey, MessageKey> = {
  "local-llm.install-dialog.fit.roomy": "local-llm.market.fit.roomy",
  "local-llm.install-dialog.fit.ok": "local-llm.market.fit.good",
  "local-llm.install-dialog.fit.tight": "local-llm.market.fit.tight",
  "local-llm.install-dialog.fit.over": "local-llm.market.fit.over",
};

/** Protocol-value mapping; wire fit labels never become translated copy. */
export const FIT_TONE: Record<string, FitTone> = Object.fromEntries(
  Object.entries(FIT_LABEL_KEYS).map(([label, key]) => [label, FIT_TONE_BY_KEY[key]]),
);

export const FIT_LABEL_KEY: Record<string, MessageKey> = Object.fromEntries(
  Object.entries(FIT_LABEL_KEYS).map(([label, key]) => [label, MARKET_FIT_KEY[key]]),
);

export const CTX_CHIPS: Array<[number, string]> = [
  [4096, "4K"],
  [32768, "32K"],
  [131072, "128K"],
];
export const DEFAULT_CTX = 32768;
export const DEFAULT_FMT = "all" as const;
export const DEFAULT_TASK = "text-generation";
export const DEFAULT_SORT: MarketSort = "trending";
export const PAGE_SIZE = 20;

export const BASIS_TEXT: Record<MarketFitBasis, MessageKey> = {
  "gguf-header": "local-llm.market.basis.gguf-header",
  "mlx-config": "local-llm.market.basis.mlx-config",
  "size-only": "local-llm.market.basis.size-only",
};

export const SOURCE_CHIPS: Array<["all" | MarketSourceId, MessageKey]> = [
  ["all", "local-llm.market.source.all"],
  ["hf", "local-llm.source.hf"],
  ["ms", "local-llm.source.ms"],
];

export const FMT_CHIPS: Array<["all" | "mlx" | "gguf", MessageKey]> = [
  ["all", "local-llm.market.format.all"],
  ["mlx", "local-llm.market.format.mlx"],
  ["gguf", "local-llm.market.format.gguf"],
];

export const QUANT_CHIPS: string[] = ["4", "6", "8"];

export const FIT_CHIPS: Array<[MarketFitLabel, MessageKey]> = (Object.keys(FIT_LABEL_KEYS) as MarketFitLabel[])
  .filter((label) => FIT_TONE[label] !== "over")
  .map((label) => [label, FIT_LABEL_KEY[label]]);

export const SORT_OPTIONS: Array<[MarketSort, MessageKey]> = [
  ["trending", "local-llm.market.sort.trending"],
  ["downloads", "local-llm.market.sort.downloads"],
  ["likes", "local-llm.market.sort.likes"],
  ["modified", "local-llm.market.sort.modified"],
];

export const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** Build per-source model page URL because merged rows may exist on both upstreams. */
export function pageUrl(source: MarketSourceId, id: string): string {
  return source === "hf" ? `https://huggingface.co/${id}` : `https://modelscope.cn/models/${id}`;
}

export function openUpstream(url: string) {
  window.open(url, "_blank", "noopener");
}

export function fmtCount(n: number | null | undefined): string {
  if (n == null) return "—";
  if (n >= 1_000_000_000) return `${(n / 1_000_000_000).toFixed(1)}B`;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

/** Format an ISO date string into a locale-aware short month-day label. */
export function fmtShortDate(raw: string | null | undefined, locale: Locale | string): string | null {
  if (!raw) return null;
  const isoDay = /^(\d{4})-(\d{2})-(\d{2})/.exec(raw);
  const parsed = isoDay ? new Date(Number(isoDay[1]), Number(isoDay[2]) - 1, Number(isoDay[3])) : new Date(raw);
  if (Number.isNaN(parsed.getTime())) return raw;
  try {
    return new Intl.DateTimeFormat(locale, { month: "short", day: "numeric" }).format(parsed);
  } catch {
    return raw;
  }
}

export function sizeText(m: Pick<MarketModel, "size_human" | "size_bytes">, t: PluginT, locale: string): string {
  if (m.size_human) return m.size_human;
  if (m.size_bytes != null) return formatBytes(m.size_bytes, { locale, style: "compact" });
  return t("local-llm.market.row.size-unknown");
}

export function formatQuantFmt(m: { quant_bits?: number | null; format?: string | null }): {
  quant: string | null;
  fmt: string | null;
} {
  return {
    quant: m.quant_bits != null ? `${m.quant_bits}bit` : null,
    fmt: m.format || null,
  };
}

export function fmtCtx(n: number | null | undefined): string {
  if (typeof n !== "number" || !Number.isFinite(n) || n <= 0) return "—";
  if (n >= 1024 * 1024) return `${(n / 1024 / 1024).toFixed(1)}M`;
  if (n >= 1024) return `${Math.round(n / 1024)}K`;
  return String(n);
}

export interface FitInfo {
  curve: MarketFitPoint[] | null;
  maxCtx: number | null;
  maxCtxHuman: string | null;
  maxCtxNote: string | null;
  basis: MarketFitBasis | null;
  basisNote: string | null;
  limitHuman: string | null;
  arch: MarketArch | null;
}

/** Read multi-context fit fields from either nested machine_fit or top-level response. */
export function fitInfo(fit?: MarketFit | null, top?: MarketFitCurve | null): FitInfo {
  const arch = fit?.arch ?? top?.arch ?? null;
  const raw = fit?.fit_curve ?? top?.fit_curve ?? null;
  let curve: MarketFitPoint[] | null = null;
  if (Array.isArray(raw) && raw.length) {
    const by = new Map<number, MarketFitPoint>();
    for (const p of raw) {
      if (!p || typeof p.ctx !== "number" || !Number.isFinite(p.ctx) || p.ctx <= 0) continue;
      if (arch?.ctx_max && p.ctx > arch.ctx_max) continue;
      const cur = by.get(p.ctx);
      by.set(p.ctx, cur ? { ...cur, ...p } : p);
    }
    const list = [...by.values()].sort((a, b) => a.ctx - b.ctx);
    if (list.length) curve = list;
  }
  return {
    curve,
    maxCtx: fit?.max_ctx ?? top?.max_ctx ?? null,
    maxCtxHuman: fit?.max_ctx_human ?? top?.max_ctx_human ?? null,
    maxCtxNote: fit?.max_ctx_note ?? top?.max_ctx_note ?? null,
    basis: fit?.basis ?? top?.basis ?? null,
    basisNote: fit?.fit_basis_note ?? top?.fit_basis_note ?? null,
    limitHuman: fit?.gpu_limit_human ?? top?.gpu_limit_human ?? null,
    arch,
  };
}

export function curveSummary(models: readonly MarketModel[]): {
  curves: Map<string, MarketFitPoint[] | null>;
  anyCurve: boolean;
} {
  const curves = new Map<string, MarketFitPoint[] | null>();
  for (const m of Array.isArray(models) ? models : []) {
    if (!m || !m.id) continue;
    curves.set(m.id, fitInfo(m.machine_fit, m as MarketFitCurve).curve);
  }
  return { curves, anyCurve: [...curves.values()].some(Boolean) };
}

/** Select the highest curve point not exceeding the chosen context length. */
export function pointAt(curve: MarketFitPoint[], ctx: number): MarketFitPoint {
  const hit = curve.find((p) => p.ctx === ctx);
  if (hit) return hit;
  const below = curve.filter((p) => p.ctx <= ctx);
  return below.length ? below[below.length - 1] : curve[0];
}

export const LOW_MEMORY_THRESHOLD_BYTES = 8 * 1024 * 1024 * 1024;

export function isLowMemoryMachine(mach: MarketMachine | null | undefined): boolean {
  if (!mach) return false;
  if (typeof mach.low_memory === "boolean") return mach.low_memory;
  return typeof mach.mem_bytes === "number" && mach.mem_bytes > 0 && mach.mem_bytes <= LOW_MEMORY_THRESHOLD_BYTES;
}

export function isEstimatedMemoryMachine(mach: MarketMachine | null | undefined): boolean {
  return Boolean(mach && (mach.memory_kind === "estimated" || mach.is_apple_silicon === false));
}

export function tierHint(mach: MarketMachine | null, t: PluginT): string {
  if (!mach) return t("local-llm.market.tier-hint.fallback");
  const estimated = isEstimatedMemoryMachine(mach);
  const tiers = (mach.tiers || [])
    .map((tier) => {
      const key = FIT_LABEL_KEYS[tier.label as keyof typeof FIT_LABEL_KEYS];
      const label = key ? t(key) : tier.label;
      return tier.max_human
        ? t("local-llm.market.tier-hint.tier-max", { label, max: tier.max_human })
        : t("local-llm.market.tier-hint.tier-more", { label });
    })
    .join(" · ");
  const cap = mach.gpu_limit_human
    ? t(estimated ? "local-llm.market.tier-hint.estimate-limit" : "local-llm.market.tier-hint.gpu-limit", {
        limit: mach.gpu_limit_human,
        total: mach.mem_human ?? "?",
      })
    : t(estimated ? "local-llm.market.tier-hint.memory-system" : "local-llm.market.tier-hint.memory", {
        total: mach.mem_human ?? "?",
      });
  return `${cap}\n${tiers}`;
}

export function taskLabel(slug: string | null, tasks: MarketTaskOption[]): string | null {
  if (!slug) return null;
  return tasks.find((t) => t.slug === slug)?.label ?? slug;
}
