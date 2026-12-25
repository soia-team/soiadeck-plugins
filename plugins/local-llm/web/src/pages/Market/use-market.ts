import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { useLlmPageTabs } from "../../hooks/use-llm-navigation";
import { usePluginMessages } from "../../i18n";
import { cacheInvalidate } from "../../cache/host";
import { go } from "../../state/host-router";
import type {
  MarketMachine,
  MarketModel,
  MarketSearchResponse,
  MarketSort,
  MarketSourceId,
  MarketTaskOption,
} from "../../types/dto";
import { fetchMarketMachine, fetchTaskOptions } from "./api";
import {
  consumePendingScrollRestore,
  deriveMarketView,
  executeMarketSearch,
  readMarketSnapshot,
  readScrollTop,
  restoreScrollTop,
  saveMarketSnapshot,
} from "./market-view";
import { DEFAULT_CTX, DEFAULT_FMT, DEFAULT_SORT, DEFAULT_TASK, sleep } from "./model";
import { useMarketTasks } from "./use-market-tasks";
import { localizeSentences } from "../../lib/sentence";

function toggleInList(list: string[], value: string): string[] {
  return list.includes(value) ? list.filter((item) => item !== value) : [...list, value];
}

function removeFromList(list: string[], value: string): string[] {
  return list.filter((item) => item !== value);
}

function useMarketMetadata(alive: MutableRefObject<boolean>) {
  const [mach, setMach] = useState<MarketMachine | null>(null);
  const [machErr, setMachErr] = useState<string | null>(null);
  const [taskOpts, setTaskOpts] = useState<MarketTaskOption[]>([]);

  useEffect(() => {
    let cancelled = false;
    fetchMarketMachine()
      .then((m) => {
        if (alive.current && !cancelled) setMach(m);
      })
      .catch((e) => {
        if (alive.current && !cancelled) setMachErr((e as Error).message);
      });
    return () => {
      cancelled = true;
    };
  }, [alive]);

  useEffect(() => {
    let cancelled = false;
    fetchTaskOptions()
      .then((r) => {
        if (alive.current && !cancelled) setTaskOpts(r.tasks || []);
      })
      .catch(() => {
        // Older backends without /api/market/tasks-list simply omit the task chip group.
      });
    return () => {
      cancelled = true;
    };
  }, [alive]);

  return { mach, machErr, taskOpts };
}

function useMarketFilterState() {
  const [saved] = useState(() => readMarketSnapshot());
  const [ctx, setCtx] = useState(saved?.ctx ?? DEFAULT_CTX);
  const [q, setQ] = useState(saved?.q ?? "");
  const [src, setSrc] = useState<"all" | MarketSourceId>(saved?.src ?? "all");
  const [fmt, setFmt] = useState<"all" | "mlx" | "gguf">(saved?.fmt ?? DEFAULT_FMT);
  const [selectedTasks, setSelectedTasks] = useState<string[]>(saved?.selectedTasks ?? [DEFAULT_TASK]);
  const [quants, setQuants] = useState<string[]>(saved?.quants ?? []);
  const [fits, setFits] = useState<string[]>(saved?.fits ?? []);
  const [sort, setSort] = useState<MarketSort>(saved?.sort ?? DEFAULT_SORT);
  const [page, setPage] = useState(saved?.page ?? 1);
  const [taskMore, setTaskMore] = useState(saved?.taskMore ?? false);

  useEffect(() => {
    const prev = readMarketSnapshot();
    saveMarketSnapshot({
      q,
      src,
      fmt,
      selectedTasks,
      quants,
      fits,
      sort,
      page,
      ctx,
      taskMore,
      scrollTop: prev?.scrollTop ?? 0,
      pendingRestoreScroll: prev?.pendingRestoreScroll ?? false,
    });
  }, [q, src, fmt, selectedTasks, quants, fits, sort, page, ctx, taskMore]);

  const pick = <T>(set: (v: T) => void, v: T) => {
    set(v);
    setPage(1);
  };

  function clearFilters() {
    setCtx(DEFAULT_CTX);
    setSrc("all");
    setFmt("all");
    setSelectedTasks([]);
    setQuants([]);
    setFits([]);
    setPage(1);
  }

  return {
    ctx,
    setCtx,
    q,
    setQ: (v: string) => pick(setQ, v),
    src,
    setSrc: (v: "all" | MarketSourceId) => pick(setSrc, v),
    fmt,
    setFmt: (v: "all" | "mlx" | "gguf") => pick(setFmt, v),
    selectedTasks,
    toggleTask: (slug: string) => {
      setSelectedTasks((prev) => toggleInList(prev, slug));
      setPage(1);
    },
    removeTask: (slug: string) => {
      setSelectedTasks((prev) => removeFromList(prev, slug));
      setPage(1);
    },
    quants,
    toggleQuant: (bits: string) => {
      setQuants((prev) => toggleInList(prev, bits));
      setPage(1);
    },
    removeQuant: (bits: string) => {
      setQuants((prev) => removeFromList(prev, bits));
      setPage(1);
    },
    fits,
    toggleFit: (value: string) => {
      setFits((prev) => toggleInList(prev, value));
      setPage(1);
    },
    removeFit: (val: string) => {
      setFits((prev) => removeFromList(prev, val));
      setPage(1);
    },
    sort,
    setSort: (value: MarketSort) => pick(setSort, value),
    page,
    setPage,
    taskMore,
    toggleTaskMore: () => setTaskMore((v) => !v),
    clearFilters,
  };
}

export function useMarket(
  pageRef: MutableRefObject<HTMLDivElement | null>,
  listTop: MutableRefObject<HTMLDivElement | null>,
) {
  const { t, locale } = usePluginMessages();
  const pageTabs = useLlmPageTabs("market", t);
  const alive = useRef(true);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const { mach, machErr, taskOpts } = useMarketMetadata(alive);
  const filters = useMarketFilterState();
  const [data, setData] = useState<MarketSearchResponse | null>(null);

  useEffect(() => {
    if (mach?.is_apple_silicon === false && filters.fmt === "mlx") {
      filters.setFmt("gguf");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mach?.is_apple_silicon, filters.fmt]);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<unknown>(null);

  const reqSeq = useRef(0);
  const first = useRef(true);

  async function search(immediate: boolean) {
    const seq = ++reqSeq.current;
    if (immediate) {
      setLoading(true);
      setErr(null);
    }
    if (!immediate) await sleep(400);
    if (!alive.current || reqSeq.current !== seq) return;
    setLoading(true);
    setErr(null);
    try {
      const d = await executeMarketSearch({
        q: filters.q,
        source: filters.src,
        fmt: filters.fmt,
        tasks: filters.selectedTasks,
        quants: filters.quants,
        fits: filters.fits,
        sort: filters.sort,
        page: filters.page,
      });
      if (!alive.current || reqSeq.current !== seq) return;
      setData(d);
    } catch (e) {
      if (!alive.current || reqSeq.current !== seq) return;
      // Preserve previous list data when a refresh fails so the user can retry without losing context.
      setErr(e);
    } finally {
      if (alive.current && reqSeq.current === seq) setLoading(false);
    }
  }

  async function retrySearch() {
    await cacheInvalidate(["market", "search"]).catch(() => undefined);
    return search(true);
  }

  const lastQ = useRef(filters.q);
  useEffect(() => {
    const typed = lastQ.current !== filters.q;
    lastQ.current = filters.q;
    const immediate = first.current || !typed;
    first.current = false;
    void search(immediate);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    filters.q,
    filters.src,
    filters.fmt,
    filters.selectedTasks,
    filters.quants,
    filters.fits,
    filters.sort,
    filters.page,
  ]);

  useEffect(() => {
    if (!data || loading) return;
    const top = consumePendingScrollRestore();
    if (top == null) return;
    requestAnimationFrame(() => restoreScrollTop(pageRef.current, top));
  }, [data, loading, pageRef]);

  function goPage(next: number) {
    if (next < 1 || next === filters.page) return;
    filters.setPage(next);
    listTop.current?.scrollIntoView({ block: "start", behavior: "auto" });
  }

  function openDetailPage(m: MarketModel) {
    saveMarketSnapshot({
      q: filters.q,
      src: filters.src,
      fmt: filters.fmt,
      selectedTasks: filters.selectedTasks,
      quants: filters.quants,
      fits: filters.fits,
      sort: filters.sort,
      page: filters.page,
      ctx: filters.ctx,
      taskMore: filters.taskMore,
      scrollTop: readScrollTop(pageRef.current),
      pendingRestoreScroll: true,
    });
    const sources = Array.isArray(m.sources) ? m.sources : [];
    const sid = sources.includes("hf") ? "hf" : (sources[0] ?? "hf");
    go("llm", "market-detail", `${sid}:${m.id}`);
  }

  const said = localizeSentences({ mach, data }, t);
  const taskState = useMarketTasks({ alive, t, onAfterUninstall: () => search(true) });
  const view = deriveMarketView({
    mach: said.mach,
    data: said.data,
    loading,
    src: filters.src,
    fmt: filters.fmt,
    page: filters.page,
    ctx: filters.ctx,
    tasksSelected: filters.selectedTasks,
    quants: filters.quants,
    fits: filters.fits,
    taskOpts,
    taskMore: filters.taskMore,
    tasks: taskState.tasks,
    t,
    setCtx: filters.setCtx,
    setSrc: filters.setSrc,
    setFmt: filters.setFmt,
    removeTask: filters.removeTask,
    removeQuant: filters.removeQuant,
    removeFit: filters.removeFit,
  });

  return {
    t,
    locale,
    pageTabs,
    mach: said.mach,
    machErr,
    ...filters,
    data: said.data,
    loading,
    err,
    taskOpts,
    search,
    retrySearch,
    goPage,
    openDetailPage,
    ...taskState,
    tasks: localizeSentences(taskState.tasks, t),
    ...view,
  };
}
