import type { PluginT } from "../../i18n";
import type {
  MarketMachine,
  MarketModel,
  MarketSearchResponse,
  MarketSort,
  MarketSource,
  MarketSourceId,
  MarketTask,
  MarketTaskOption,
} from "../../types/dto";
import { searchMarket } from "./api";
import { CTX_CHIPS, DEFAULT_CTX, FIT_LABEL_KEY, PAGE_SIZE, curveSummary, fmtCtx } from "./model";

export type MarketSourceFilter = "all" | MarketSourceId;

export interface MarketFilterSnapshot {
  q: string;
  src: MarketSourceFilter;
  fmt: "all" | "mlx" | "gguf";
  selectedTasks: string[];
  quants: string[];
  fits: string[];
  sort: MarketSort;
  page: number;
  ctx: number;
  taskMore: boolean;
  scrollTop: number;
  pendingRestoreScroll: boolean;
}

let marketSnapshot: MarketFilterSnapshot | null = null;

export function readMarketSnapshot(): MarketFilterSnapshot | null {
  return marketSnapshot;
}

export function saveMarketSnapshot(next: MarketFilterSnapshot): void {
  marketSnapshot = next;
}

export function consumePendingScrollRestore(): number | null {
  if (!marketSnapshot || !marketSnapshot.pendingRestoreScroll) return null;
  const top = marketSnapshot.scrollTop;
  marketSnapshot = { ...marketSnapshot, pendingRestoreScroll: false };
  return top;
}

export function getLastMarketCtx(): number {
  return marketSnapshot?.ctx ?? DEFAULT_CTX;
}

/** Find nearest scrollable ancestor from a page-owned ref without coupling to shell selectors. */
export function findScrollContainer(root: HTMLElement | null): HTMLElement | null {
  let node = root?.parentElement ?? null;
  while (node && node !== document.body && node !== document.documentElement) {
    const oy = getComputedStyle(node).overflowY;
    if ((oy === "auto" || oy === "scroll") && node.scrollHeight > node.clientHeight) {
      return node;
    }
    node = node.parentElement;
  }
  return null;
}

export function readScrollTop(root: HTMLElement | null): number {
  const container = findScrollContainer(root);
  return container ? container.scrollTop : window.scrollY;
}

export function restoreScrollTop(root: HTMLElement | null, top: number): void {
  const container = findScrollContainer(root);
  if (container) {
    container.scrollTop = top;
    return;
  }
  window.scrollTo({ top, behavior: "auto" });
}

export interface MarketDerivedInput {
  mach: MarketMachine | null;
  data: MarketSearchResponse | null;
  loading: boolean;
  src: MarketSourceFilter;
  fmt: "all" | "mlx" | "gguf";
  page: number;
  ctx: number;
  tasksSelected: string[];
  quants: string[];
  fits: string[];
  taskOpts: MarketTaskOption[];
  taskMore: boolean;
  tasks: MarketTask[];
  t: PluginT;
  setCtx: (v: number) => void;
  setSrc: (v: MarketSourceFilter) => void;
  setFmt: (v: "all" | "mlx" | "gguf") => void;
  removeTask: (slug: string) => void;
  removeQuant: (bits: string) => void;
  removeFit: (value: string) => void;
}

export function deriveMarketView({
  mach,
  data,
  loading,
  src,
  fmt,
  page,
  ctx,
  tasksSelected,
  quants,
  fits,
  taskOpts,
  taskMore,
  tasks,
  t,
  setCtx,
  setSrc,
  setFmt,
  removeTask,
  removeQuant,
  removeFit,
}: MarketDerivedInput) {
  const engineReady = (name: string) => !mach || (mach.engines || []).some((e) => e.name === name && e.installed);
  const fitLabel = (label: string) => (FIT_LABEL_KEY[label] ? t(FIT_LABEL_KEY[label]) : label);

  const TASK_LABEL_KEYS = {
    "text-generation": "local-llm.market.task.text-generation",
    "image-text-to-text": "local-llm.market.task.image-text-to-text",
    "automatic-speech-recognition": "local-llm.market.task.automatic-speech-recognition",
    "text-to-speech": "local-llm.market.task.text-to-speech",
    "text-to-image": "local-llm.market.task.text-to-image",
    "feature-extraction": "local-llm.market.task.feature-extraction",
    "text-to-video": "local-llm.market.task.text-to-video",
  } as const;

  const taskOptsLocalized = taskOpts.map((opt) => {
    const key = TASK_LABEL_KEYS[opt.slug as keyof typeof TASK_LABEL_KEYS];
    return {
      ...opt,
      label: key ? t(key) : opt.label,
    };
  });

  const activeFilters: Array<[string, string, () => void]> = [
    ...(ctx !== DEFAULT_CTX
      ? [[t("local-llm.market.ctx.label"), fmtCtx(ctx), () => setCtx(DEFAULT_CTX)] as [string, string, () => void]]
      : []),
    ...(src !== "all"
      ? [
          [
            t("local-llm.market.dim.source"),
            t(src === "hf" ? "local-llm.source.hf" : "local-llm.source.ms"),
            () => setSrc("all"),
          ] as [string, string, () => void],
        ]
      : []),
    ...(fmt !== "all"
      ? [[t("local-llm.market.dim.format"), fmt.toUpperCase(), () => setFmt("all")] as [string, string, () => void]]
      : []),
    ...tasksSelected.map(
      (slug) =>
        [
          t("local-llm.market.dim.task"),
          taskOptsLocalized.find((o) => o.slug === slug)?.label ?? slug,
          () => removeTask(slug),
        ] as [string, string, () => void],
    ),
    ...quants.map(
      (bits) =>
        [t("local-llm.market.dim.quant"), t("local-llm.market.quant.bit", { bits }), () => removeQuant(bits)] as [
          string,
          string,
          () => void,
        ],
    ),
    ...fits.map(
      (label) =>
        [t("local-llm.market.dim.fit"), fitLabel(label), () => removeFit(label)] as [string, string, () => void],
    ),
  ];

  const srcs = Array.isArray(data?.sources) ? data.sources : [];
  const rawModels = Array.isArray(data?.models) ? data.models : [];
  const models =
    mach?.is_apple_silicon === false ? rawModels.filter((m) => (m.format || "").toUpperCase() !== "MLX") : rawModels;
  const failedSrcs = srcs.filter((s) => !s.ok);
  const okSrcs = srcs.filter((s) => s.ok);
  const sourceLabel = (s: { id: string; name: string }) => {
    if (s.id === "hf") return t("local-llm.source.hf");
    if (s.id === "ms") return t("local-llm.source.ms");
    if (s.id === "cache") return t("local-llm.source.cache");
    return s.name;
  };
  const sourceNoteText = (s: {
    id: string;
    name: string;
    note?: string | null;
    note_code?: string | null;
    note_args?: Record<string, string | number> | null;
  }) => {
    if (s.note_code === "cache_age") {
      return t("local-llm.market.src-note.cache-age", { minutes: s.note_args?.minutes ?? 1 });
    }
    if (s.note_code === "ms_no_size") {
      return t("local-llm.market.src-note.ms-no-size");
    }
    if (!s.note) return null;
    const name = sourceLabel(s);
    return s.note.startsWith(name) || s.note.startsWith(s.name) ? s.note : `${name} ${s.note}`;
  };
  const upstreamMsg = failedSrcs.length
    ? failedSrcs
        .map((s) =>
          s.error
            ? t("local-llm.market.upstream.failed-detail", { name: sourceLabel(s), error: s.error })
            : t("local-llm.market.upstream.failed", { name: sourceLabel(s) }),
        )
        .join(t("local-llm.market.filtered.separator")) +
      (okSrcs.length
        ? t("local-llm.market.upstream.partial", { sources: okSrcs.map(sourceLabel).join(" + ") })
        : t("local-llm.market.upstream.empty"))
    : null;

  const dlCount = tasks.filter((item) => item.state === "downloading" || item.state === "verifying").length;

  const sourceFacts = srcs.map((s) => {
    const name = sourceLabel(s);
    if (!s.ok) {
      return t("local-llm.market.head.source-failed", { name });
    }
    if (typeof s.total === "number") {
      return `${name} ${t("local-llm.market.src-note.total", { count: s.total.toLocaleString() })}`;
    }
    return t("local-llm.market.head.source-total-unknown", { name });
  });

  const headFacts: string[] = [];
  if (data) {
    headFacts.push(t("local-llm.market.head.page", { page }));
    headFacts.push(t("local-llm.market.head.page-count", { count: models.length }));
  }
  if (dlCount > 0) {
    headFacts.push(t("local-llm.market.head.downloading", { count: dlCount }));
  }
  if (sourceFacts.length > 0) {
    headFacts.push(sourceFacts.join(t("local-llm.market.src-note.separator")));
  }

  const srcExtraNotes = okSrcs.map((s) => sourceNoteText(s)).filter(Boolean) as string[];

  const showLoading = loading && !data;
  const filteredOut = data?.filtered_out ?? 0;
  const { curves, anyCurve } = curveSummary(models);

  const ctxChips: Array<[number, string]> = CTX_CHIPS.some(([v]) => v === ctx)
    ? CTX_CHIPS
    : [...CTX_CHIPS, [ctx, fmtCtx(ctx)] as [number, string]].sort((a, b) => a[0] - b[0]);

  const hasMore = data?.has_more !== false;

  const shownTasks = taskMore
    ? taskOptsLocalized
    : taskOptsLocalized.filter((item) => item.hot || tasksSelected.includes(item.slug));
  const hiddenTaskCount = taskOptsLocalized.length - shownTasks.length;

  return {
    engineReady,
    fitLabel,
    activeFilters,
    okSrcs,
    upstreamMsg,
    headFacts,
    srcExtraNotes,
    showLoading,
    filteredOut,
    curves,
    anyCurve,
    ctxChips,
    hasMore,
    shownTasks,
    hiddenTaskCount,
    visibleModels: models,
  };
}

function sortMergedModels(models: MarketModel[], sort: MarketSort): MarketModel[] {
  if (sort === "trending") return models;
  return [...models].sort((a, b) => {
    if (sort === "downloads") return (b.downloads ?? 0) - (a.downloads ?? 0);
    if (sort === "likes") return (b.likes ?? 0) - (a.likes ?? 0);
    return (b.last_modified ?? "").localeCompare(a.last_modified ?? "");
  });
}

function mergeMarketResponses(
  responses: MarketSearchResponse[],
  sort: MarketSort,
  page: number,
  limit: number,
): MarketSearchResponse {
  const modelById = new Map<string, MarketModel>();
  const sourceById = new Map<string, MarketSource>();
  let filteredOut = 0;

  for (const res of responses) {
    filteredOut += res.filtered_out ?? 0;
    for (const src of res.sources ?? []) {
      const prev = sourceById.get(src.id);
      if (!prev) {
        sourceById.set(src.id, { ...src });
      } else {
        sourceById.set(src.id, {
          ...prev,
          ok: prev.ok || src.ok,
          error: prev.ok || src.ok ? null : (prev.error ?? src.error),
          note: prev.note ?? src.note,
          total: prev.total ?? src.total,
        });
      }
    }
    for (const row of res.models ?? []) {
      const existing = modelById.get(row.id);
      if (!existing) {
        modelById.set(row.id, row);
      } else {
        const mergedSources = Array.from(new Set([...(existing.sources ?? []), ...(row.sources ?? [])]));
        modelById.set(row.id, { ...existing, sources: mergedSources });
      }
    }
  }

  return {
    query: responses[0]?.query ?? "",
    page,
    limit,
    has_more: responses.some((r) => r.has_more !== false),
    filtered_out: filteredOut,
    sources: [...sourceById.values()],
    models: sortMergedModels([...modelById.values()], sort),
  };
}

/** Combine single-value backend search with client-side multi-select filtering for >1 selections. */
export async function executeMarketSearch(input: {
  q: string;
  source: MarketSourceFilter;
  fmt: "all" | "mlx" | "gguf";
  tasks: string[];
  quants: string[];
  fits: string[];
  sort: MarketSort;
  page: number;
}): Promise<MarketSearchResponse> {
  const quantParam = input.quants.length === 1 ? input.quants[0] : "";
  const fitParam = input.fits.length === 1 ? input.fits[0] : "";
  const taskTargets = input.tasks.length > 0 ? input.tasks : [""];
  const responses = await Promise.all(
    taskTargets.map((taskSlug) =>
      searchMarket({
        q: input.q,
        source: input.source,
        fmt: input.fmt,
        task: taskSlug,
        quant: quantParam,
        fit: fitParam,
        sort: input.sort,
        page: input.page,
        limit: PAGE_SIZE,
      }),
    ),
  );
  const base =
    responses.length === 1 ? responses[0] : mergeMarketResponses(responses, input.sort, input.page, PAGE_SIZE);

  if (input.quants.length === 0 && input.fits.length === 0) return base;

  const models = Array.isArray(base.models) ? base.models : [];
  const kept = models.filter((m) => {
    if (input.quants.length > 0) {
      if (m.quant_bits == null || !input.quants.includes(String(m.quant_bits))) return false;
    }
    if (input.fits.length > 0) {
      const label = m.machine_fit?.label ?? null;
      if (!label || !input.fits.includes(label)) return false;
    }
    return true;
  });
  return {
    ...base,
    models: kept,
    filtered_out: (base.filtered_out ?? 0) + (models.length - kept.length),
  };
}
