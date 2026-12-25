import type { StyleXStyles } from "@stylexjs/stylex";
import { formatBytes, type BadgeProps, type StatusDotVariant } from "@soiadeck/ui-system-ts";
import type { Locale } from "@soiadeck/i18n-ts";
import { FIT_LABEL_KEYS, type FitToneKey } from "../../i18n/fit-labels";
import type { PluginT } from "../../i18n";
import type { MessageKey } from "../../i18n/generated/messages.js";
import type { MarketFitPoint, Model } from "../../types/dto";
import { modelDetailStyles as s } from "./model-detail.stylex";
import type { DailyCell, ModelHistPoint, ModelHistoryData } from "./types";

export const STATE_LABEL: Record<string, MessageKey> = {
  checking: "local-llm.model-detail.state.checking",
  downloading: "local-llm.model-detail.state.downloading",
  loading: "local-llm.model-detail.state.loading",
  referenced: "local-llm.model-detail.state.referenced",
  running: "local-llm.model-detail.state.running",
  stopped: "local-llm.model-detail.state.stopped",
  unknown: "local-llm.model-detail.state.unknown",
};

export const STATE_VARIANT: Record<string, StatusDotVariant> = {
  checking: "accent",
  downloading: "accent",
  loading: "accent",
  referenced: "accent",
  running: "success",
  stopped: "neutral",
  unknown: "neutral",
};

export const STATE_BADGE_VARIANT: Record<string, BadgeProps["variant"]> = {
  checking: "blue",
  downloading: "blue",
  loading: "blue",
  referenced: "purple",
  running: "green",
  stopped: "neutral",
  unknown: "orange",
};

export const DAY_LEVEL: Record<string, { labelKey: MessageKey; swatch: StyleXStyles }> = {
  ok: { labelKey: "local-llm.model-detail.day.ok", swatch: s.cellOk },
  warn: { labelKey: "local-llm.model-detail.day.warn", swatch: s.cellWarn },
  bad: { labelKey: "local-llm.model-detail.day.bad", swatch: s.cellBad },
  untested: { labelKey: "local-llm.model-detail.day.untested", swatch: s.cellUntested },
  none: { labelKey: "local-llm.model-detail.day.none", swatch: s.swatchNone },
};

export const DAY_CELL_STYLE: Record<DailyCell["level"], StyleXStyles> = {
  ok: s.cellOk,
  warn: s.cellWarn,
  bad: s.cellBad,
  untested: s.cellUntested,
  none: s.cellNone,
};

export const LEGEND_ORDER: DailyCell["level"][] = ["ok", "warn", "bad", "untested", "none"];

export const LEVEL_VARIANT: Record<string, StatusDotVariant> = {
  ok: "success",
  warn: "warning",
  bad: "error",
  idle: "neutral",
};

/** Granularity options accepted by the model history API: 1h, 6h, 24h, 7d. */
export const RANGES: Array<[MessageKey, number]> = [
  ["local-llm.model-detail.range.h1", 1],
  ["local-llm.model-detail.range.h6", 6],
  ["local-llm.model-detail.range.h24", 24],
  ["local-llm.model-detail.range.d7", 168],
];

const FIT_BADGE_BY_KEY: Record<FitToneKey, { variant: BadgeProps["variant"]; cellStyle: StyleXStyles | null }> = {
  "local-llm.install-dialog.fit.roomy": { variant: "green", cellStyle: null },
  "local-llm.install-dialog.fit.ok": { variant: "cyan", cellStyle: null },
  "local-llm.install-dialog.fit.tight": { variant: "orange", cellStyle: s.fitCellWarn },
  "local-llm.install-dialog.fit.over": { variant: "red", cellStyle: s.fitCellBad },
};

const FIT_MODEL_LABEL_KEY: Record<FitToneKey, MessageKey> = {
  "local-llm.install-dialog.fit.roomy": "local-llm.models.fit.roomy",
  "local-llm.install-dialog.fit.ok": "local-llm.models.fit.fits",
  "local-llm.install-dialog.fit.tight": "local-llm.models.fit.tight",
  "local-llm.install-dialog.fit.over": "local-llm.models.fit.over",
};

const pad = (n: number) => String(n).padStart(2, "0");

export const clock = (ts: number) => `${pad(new Date(ts * 1000).getHours())}:${pad(new Date(ts * 1000).getMinutes())}`;

export const stamp = (ts: number) => {
  const d = new Date(ts * 1000);
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

export const fmtPct = (v: number) => `${v.toFixed(1)}%`;
export const fmtGb = (v: number) => `${v.toFixed(1)} GB`;
export const fmtTokValue = (v: number) => `${v.toFixed(1)} tok/s`;
export const fmtMs = (v: number | null | undefined) => (v == null ? "—" : `${Math.round(v)} ms`);
export const fmtTok = (v: number | null | undefined) => (v == null ? "—" : `${v.toFixed(1)} tok/s`);

export const dayLabel = (ts: number) => {
  const d = new Date(ts * 1000);
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
};

export const pct = (a: number, b: number) => (b ? `${((a / b) * 100).toFixed(1)}%` : "—");

const msPerTok = (tokS: number | null | undefined) => (tokS == null || tokS <= 0 ? null : 1000 / tokS);

function buildTicksFromTs(timestamps: number[]): string[] {
  if (timestamps.length < 2) return [];
  if (timestamps.length === 2) return timestamps.map((ts) => clock(ts));
  const mid = Math.floor((timestamps.length - 1) / 2);
  return [clock(timestamps[0]), clock(timestamps[mid]), clock(timestamps[timestamps.length - 1])];
}

function buildPointsTicks(pts: ModelHistPoint[]): string[] {
  return buildTicksFromTs(pts.map((p) => p.ts));
}

/** Pad partial daily history to a 35-day (7x5) matrix when at least one day is present. */
export function normalizeHeatmapDays(daily: DailyCell[]): DailyCell[] {
  if (daily.length === 0) return [];
  if (daily.length >= 35) return daily.slice(-35);
  const firstDay = daily[0].day;
  const missing = 35 - daily.length;
  const padded: DailyCell[] = [];
  for (let i = missing; i > 0; i -= 1) {
    padded.push({
      day: firstDay - i * 86400,
      ran_s: 0,
      tests: 0,
      fail: 0,
      slow: 0,
      level: "none",
    });
  }
  return [...padded, ...daily];
}

export function buildHeaderMetaItems(detail: Model | null): string[] {
  if (!detail) return [];
  const topEngine = detail.engine_current ?? detail.engine;
  const topPort = detail.running?.port ?? detail.port;
  const formatPart = [detail.format, detail.quant_bits == null ? null : `${detail.quant_bits}bit`, topEngine]
    .filter(Boolean)
    .join(" · ");
  return [detail.path_display || detail.path, formatPart, topPort != null ? `:${topPort}` : null].filter(
    (item): item is string => Boolean(item),
  );
}

export function formatArchitecture(detail: Model | null, t: PluginT): string {
  if (!detail) return "—";
  const arch = detail.arch;
  const archName = arch?.name ?? detail.model_type;
  const layers = arch?.layers ?? detail.layers;
  const kvHeads = arch?.kv_heads ?? detail.kv_heads;
  const heads = arch?.heads ?? null;
  const headDim = arch?.k_len ?? null;
  const parts = [
    archName,
    layers != null ? t("local-llm.detail.assets.layers", { count: layers }) : null,
    kvHeads != null
      ? heads != null
        ? t("local-llm.detail.assets.kv-heads-ratio", { kv: kvHeads, heads })
        : t("local-llm.detail.assets.kv-heads", { kv: kvHeads })
      : null,
    headDim != null ? `head_dim ${headDim}` : null,
  ].filter(Boolean);
  return parts.length > 0 ? parts.join(" · ") : "—";
}

function formatFitNeed(point: MarketFitPoint | undefined, locale: Locale): string | null {
  if (!point) return null;
  if (point.need_human) return point.need_human;
  if (point.need_bytes && point.need_bytes > 0) {
    return formatBytes(point.need_bytes, { locale, style: "compact" });
  }
  return null;
}

export interface FitCardView {
  badgeLabel: string;
  badgeVariant: BadgeProps["variant"];
  cellStyle: StyleXStyles | null;
  note: string;
}

export function deriveFitCard(detail: Model | null, t: PluginT, locale: Locale): FitCardView {
  const fit = detail?.machine_fit;
  const rawLabel = fit?.label ?? "";
  const toneKey = rawLabel in FIT_LABEL_KEYS ? FIT_LABEL_KEYS[rawLabel as keyof typeof FIT_LABEL_KEYS] : null;
  const displayLabel = toneKey ? t(FIT_MODEL_LABEL_KEY[toneKey]) : rawLabel || "—";
  const badgeVariant = toneKey ? FIT_BADGE_BY_KEY[toneKey].variant : "neutral";
  const cellStyle = toneKey ? FIT_BADGE_BY_KEY[toneKey].cellStyle : s.fitCellNeutral;
  const badgeLabel = t("local-llm.detail.fit.badge", { label: displayLabel });

  const curve = detail?.fit_curve ?? [];
  const p32 = curve.find((p) => p.ctx === 32768) ?? curve.find((p) => p.default);
  const p128 = curve.find((p) => p.ctx === 131072);
  const need32 = formatFitNeed(p32, locale);
  const need128 = formatFitNeed(p128, locale);
  const maxCtx = detail?.max_ctx_human;

  let note = "";
  if (need32 && need128 && maxCtx) {
    note = t("local-llm.detail.fit.curve-max", { need32, need128, max_ctx: maxCtx });
  } else if (p32 && need32 && maxCtx) {
    note = t("local-llm.detail.fit.curve-single", {
      ctx: p32.label || "32K",
      need: need32,
      max_ctx: maxCtx,
    });
  } else if (detail?.max_ctx_note) {
    note = detail.max_ctx_note;
  } else if (maxCtx) {
    note = t("local-llm.detail.fit.max-ctx-only", { max_ctx: maxCtx });
  } else if (fit?.note) {
    note = fit.note;
  } else if (fit?.pct != null) {
    note = t("local-llm.detail.fit.pct-only", { pct: fit.pct });
  } else {
    note = t("local-llm.model-detail.machine-fit.empty");
  }

  return { badgeLabel, badgeVariant, cellStyle, note };
}

export interface KpiStatItem {
  id: string;
  label: string;
  value: string;
  unit?: string;
  hint: string;
  valueTone?: "accent";
}

export function deriveModelDetailView(
  detail: Model | null,
  histData: ModelHistoryData | null,
  hours: number,
  t: PluginT,
  locale: Locale,
) {
  const rt = detail?.runtime;
  const rangeKey = RANGES.find(([, h]) => h === hours)?.[0];
  const rangeLabel = rangeKey ? t(rangeKey) : t("local-llm.model-detail.duration.hours", { hours });

  const lastOk = histData?.tests.find((item) => item.ok);
  const avgTtft = histData?.test_stats.avg_ttft_ms;
  const avgTokS = histData?.test_stats.avg_tok_s;
  const msPerToken = msPerTok(avgTokS);
  const rssGb = rt?.rss_mb != null ? (rt.rss_mb / 1024).toFixed(1) : null;
  const memPct =
    rt?.rss_mb != null && detail?.gpu_limit_bytes
      ? Math.round(((rt.rss_mb * 1024 * 1024) / detail.gpu_limit_bytes) * 100)
      : (detail?.machine_fit?.pct ?? null);

  const kpiItems: KpiStatItem[] = [
    {
      id: "ttft",
      label: t("local-llm.model-detail.stat.ttft"),
      value: avgTtft == null ? "—" : String(Math.round(avgTtft)),
      unit: "ms",
      hint:
        histData && histData.test_stats.count > 0
          ? t("local-llm.detail.kpi.recent-tests", { count: histData.test_stats.count })
          : t("local-llm.detail.kpi.no-tests"),
    },
    {
      id: "per-token",
      label: t("local-llm.model-detail.stat.per-token"),
      value: msPerToken == null ? "—" : msPerToken.toFixed(1),
      unit: "ms",
      hint:
        avgTokS == null
          ? t("local-llm.detail.kpi.no-data")
          : t("local-llm.detail.kpi.approx-tok", { rate: Math.round(avgTokS) }),
    },
    {
      id: "throughput",
      label: t("local-llm.model-detail.stat.throughput"),
      value: lastOk?.tok_s == null ? "—" : String(Math.round(lastOk.tok_s)),
      unit: "tok/s",
      valueTone: "accent",
      hint: lastOk ? stamp(lastOk.ts) : t("local-llm.detail.kpi.no-tests"),
    },
    {
      id: "memory",
      label: t("local-llm.model-detail.stat.rss"),
      value: rssGb ?? "—",
      unit: "GB",
      hint:
        memPct != null
          ? t("local-llm.detail.kpi.mem-pct", { pct: memPct })
          : detail?.size
            ? t("local-llm.detail.kpi.mem-stopped", { size: detail.size })
            : t("local-llm.detail.kpi.no-data"),
    },
  ];

  const fitCard = deriveFitCard(detail, t, locale);

  const memSeries = histData
    ? [
        {
          label: t("local-llm.detail.chart.mem-series"),
          color: "var(--color-icon-purple)",
          values: histData.points.map((p) => +(p.rss_avg / 1024).toFixed(2)),
        },
      ]
    : [];
  const memTicks = histData ? buildPointsTicks(histData.points) : [];
  const pointTimes = histData ? histData.points.map((p) => clock(p.ts)) : [];

  // Prefer S2 tok_series; fall back to chronological passing tests if absent.
  const tokPoints =
    histData?.tok_series && histData.tok_series.length > 0
      ? histData.tok_series
      : (histData?.tests ?? [])
          .filter((item) => item.ok && item.tok_s != null)
          .slice()
          .reverse()
          .map((item) => ({ ts: item.ts, tok_s: item.tok_s ?? 0, ok: true }));
  const tokSeries = histData
    ? [
        {
          label: t("local-llm.detail.chart.tok-series"),
          color: "var(--color-accent)",
          values: tokPoints.map((p) => p.tok_s),
        },
      ]
    : [];
  const tokTicks = buildTicksFromTs(tokPoints.map((p) => p.ts));
  const tokTimes = tokPoints.map((p) => clock(p.ts));

  // Prefer S2 gpu_series; fall back to gpu_avg carried on points.
  const gpuPoints =
    histData?.gpu_series && histData.gpu_series.length > 0
      ? histData.gpu_series.filter((p) => p.gpu_avg != null)
      : (histData?.points ?? [])
          .filter((p) => p.gpu_avg != null)
          .map((p) => ({ ts: p.ts, gpu_avg: p.gpu_avg ?? 0, gpu_peak: p.gpu_peak ?? 0, n: p.n }));
  const gpuSeries = histData
    ? [
        {
          label: t("local-llm.detail.chart.gpu-series"),
          color: "var(--color-icon-pink)",
          values: gpuPoints.map((p) => p.gpu_avg ?? 0),
        },
      ]
    : [];
  const gpuTicks = buildTicksFromTs(gpuPoints.map((p) => p.ts));
  const gpuTimes = gpuPoints.map((p) => clock(p.ts));

  const peakRss =
    histData?.points.reduce<number | null>(
      (m, p) => (p.rss_peak == null ? m : m == null ? p.rss_peak : Math.max(m, p.rss_peak)),
      null,
    ) ?? null;
  const rssWeighted = histData?.points.reduce(
    (a, p) => (p.rss_avg == null ? a : { s: a.s + p.rss_avg * p.n, n: a.n + p.n }),
    { s: 0, n: 0 },
  );
  const avgRss = rssWeighted && rssWeighted.n ? rssWeighted.s / rssWeighted.n : null;

  const daily = histData?.daily ?? [];
  const heatmapDays = normalizeHeatmapDays(daily);
  const events = histData?.events ?? [];
  const ranDays = daily.filter((d) => d.level !== "none").length;
  const judgedDays = daily.filter((d) => d.level === "ok" || d.level === "warn" || d.level === "bad").length;
  const okDays = daily.filter((d) => d.level === "ok").length;
  const untestedDays = daily.filter((d) => d.level === "untested").length;

  const testsDesc = histData ? [...histData.tests].sort((a, b) => b.ts - a.ts) : [];

  return {
    rangeLabel,
    kpiItems,
    fitCard,
    memSeries,
    memTicks,
    pointTimes,
    tokSeries,
    tokTicks,
    tokTimes,
    gpuSeries,
    gpuTicks,
    gpuTimes,
    peakRss,
    avgRss,
    daily,
    heatmapDays,
    events,
    ranDays,
    judgedDays,
    okDays,
    untestedDays,
    testsDesc,
    testStats: histData?.test_stats,
  };
}
