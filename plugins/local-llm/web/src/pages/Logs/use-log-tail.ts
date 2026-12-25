import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { LogHistogramSelection, LogLevel, LogViewerDensity } from "@soiadeck/ui-system-ts";
import { fetchLogFile, fetchLogFileList, fetchModelLogs, tailLogInTerminal } from "./api";
import type { LogMeta } from "./api";
import {
  buildHistogramBuckets,
  buildLogKpis,
  buildPatternStats,
  countLevels,
  filterEntriesByQuery,
  filterEntriesByRange,
  findFirstTimestamp,
  parseLogEntries,
  readSession,
  sanitizeDisplayText,
  sanitizeExportContent,
  toLogViewerLines,
} from "./log-parser";
import type { LogSearchOptions, LogTimeRange, LogViewMode, ParsedLogEntry, TFunction } from "./log-parser";
import { failureText, sentence } from "../../lib/sentence";

const TAIL_POLL_MS = 3000;
const LIVE_SCROLL_SLACK_PX = 40;
const VIEWPORT_SELECTOR = '[data-testid="logs-box-viewport"]';

function usePageVisibility(): boolean {
  const [pageVisible, setPageVisible] = useState(() => (typeof document === "undefined" ? true : !document.hidden));

  useEffect(() => {
    if (typeof document === "undefined") return;
    const handleVisibility = () => setPageVisible(!document.hidden);
    document.addEventListener("visibilitychange", handleVisibility);
    return () => document.removeEventListener("visibilitychange", handleVisibility);
  }, []);

  return pageVisible;
}

function triggerSanitizedDownload(lines: readonly string[], activeName: string, count: number, t: TFunction): void {
  const safeContent = sanitizeExportContent(lines);
  const safeName = (activeName || "log").replace(/[^A-Za-z0-9._-]/g, "_");
  const blob = new Blob([safeContent], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = t("local-llm.logs.download.name", { name: safeName, lines: count });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function useLogSourceFetching(model: string | undefined, follow: boolean, lines: number, onManualLoad: () => void) {
  const [files, setFiles] = useState<string[]>([]);
  const [tailNames, setTailNames] = useState<ReadonlyMap<string, string | null>>(new Map());
  const [mineState, setMineState] = useState<{ model: string; files: string[] } | null>(null);
  const [name, setName] = useState("");
  const [content, setContent] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [appendedCount, setAppendedCount] = useState(0);
  const [path, setPath] = useState("");
  const [meta, setMeta] = useState<LogMeta | null>(null);
  const pageVisible = usePageVisibility();

  const mountedRef = useRef(true);
  const loadReqIdRef = useRef(0);
  const linesRef = useRef(lines);
  const modelRef = useRef(model);
  const prevLineCountRef = useRef(0);

  useEffect(() => {
    linesRef.current = lines;
    modelRef.current = model;
  }, [lines, model]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      loadReqIdRef.current += 1;
    };
  }, []);

  useEffect(() => {
    let alive = true;
    fetchLogFileList()
      .then((s) => {
        if (!alive) return;
        const nextFiles = s.files.map((file) => file.name);
        setFiles(nextFiles);
        setTailNames(new Map(s.files.map((file) => [file.name, file.tail_name])));
        if (!modelRef.current && nextFiles[0]) {
          setName((cur) => cur || nextFiles[0]);
        }
      })
      .catch((e) => {
        if (alive) setErr((e as Error).message);
      });
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    if (!model) return;
    let alive = true;
    void Promise.resolve()
      .then(() => {
        if (!alive) return null;
        setLoading(true);
        return fetchModelLogs(model, linesRef.current);
      })
      .then((r) => {
        if (!alive || !r) return;
        setMineState({ model, files: r.files ?? [] });
        setName(r.name || "");
        setContent(r.content ?? "");
        setPath(r.path ?? "");
        onManualLoad();
        setMeta({
          size_bytes: r.size_bytes ?? null,
          mtime: r.mtime ?? null,
          rotated: r.rotated ?? [],
          rotated_bytes: r.rotated_bytes ?? 0,
        });
        setErr(r.note || null);
      })
      .catch((e) => {
        if (alive) setErr((e as Error).message);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [model, files, onManualLoad]);

  const mine = model && mineState?.model === model ? mineState.files : null;
  const activeName = name || (!model ? (files[0] ?? "") : "");

  const load = useCallback(
    async (file: string, n: number, manual = false) => {
      if (!file) return;
      const reqId = ++loadReqIdRef.current;
      setLoading(true);
      if (manual) onManualLoad();
      try {
        const r = await fetchLogFile(file, n);
        if (!mountedRef.current || reqId !== loadReqIdRef.current) return;
        const nextContent = r.content ?? "";
        const nextCount = nextContent ? nextContent.split("\n").length : 0;
        if (!manual && prevLineCountRef.current > 0 && nextCount > prevLineCountRef.current) {
          setAppendedCount((prev) => prev + (nextCount - prevLineCountRef.current));
        }
        prevLineCountRef.current = nextCount;
        setContent(nextContent);
        setPath(r.path ?? "");
        setMeta({
          size_bytes: r.size_bytes ?? null,
          mtime: r.mtime ?? null,
          rotated: r.rotated ?? [],
          rotated_bytes: r.rotated_bytes ?? 0,
        });
        setErr(null);
      } catch (e) {
        if (!mountedRef.current || reqId !== loadReqIdRef.current) return;
        setErr((e as Error).message);
      } finally {
        if (mountedRef.current && reqId === loadReqIdRef.current) setLoading(false);
      }
    },
    [onManualLoad],
  );

  useEffect(() => {
    if (!activeName) return;
    let alive = true;
    void Promise.resolve().then(() => {
      if (alive) void load(activeName, lines);
    });
    return () => {
      alive = false;
    };
  }, [activeName, lines, load]);

  useEffect(() => {
    if (!follow || !activeName || !pageVisible) return;
    const timerId = window.setInterval(() => {
      void load(activeName, lines);
    }, TAIL_POLL_MS);
    return () => window.clearInterval(timerId);
  }, [follow, activeName, lines, pageVisible, load]);

  return {
    files,
    tailNames,
    mine,
    name: activeName,
    setName,
    content,
    err,
    loading,
    appendedCount,
    path,
    meta,
    load,
    mountedRef,
  };
}

function useFollowScrollSync(
  follow: boolean,
  newestFirst: boolean,
  view: LogViewMode,
  rowCount: number,
  viewerReady: boolean,
  setFollow: (next: boolean) => void,
  clearBrush: () => void,
) {
  const wasFollowRef = useRef(follow);
  useEffect(() => {
    const viewport = document.querySelector<HTMLElement>(VIEWPORT_SELECTOR);
    if (!viewport) return;
    if (follow && !wasFollowRef.current) {
      clearBrush();
      viewport.scrollTop = newestFirst ? 0 : viewport.scrollHeight;
    } else if (follow && newestFirst) {
      viewport.scrollTop = 0;
    }
    wasFollowRef.current = follow;
  }, [follow, newestFirst, rowCount, viewerReady, clearBrush]);

  useEffect(() => {
    if (!follow || !viewerReady) return undefined;
    const viewport = document.querySelector<HTMLElement>(VIEWPORT_SELECTOR);
    if (!viewport) return undefined;
    const onScroll = () => {
      if (newestFirst) {
        if (viewport.scrollTop > LIVE_SCROLL_SLACK_PX) setFollow(false);
      } else {
        const distFromBottom = viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight;
        if (distFromBottom > LIVE_SCROLL_SLACK_PX) setFollow(false);
      }
    };
    viewport.addEventListener("scroll", onScroll, { passive: true });
    return () => viewport.removeEventListener("scroll", onScroll);
  }, [follow, newestFirst, view, rowCount, viewerReady, setFollow]);
}

function useLogDerivedState(
  content: string,
  clearedOffset: number,
  activeName: string,
  mtime: number | null,
  range: LogTimeRange,
  q: string,
  searchOptions: LogSearchOptions,
  hiddenLevels: readonly LogLevel[],
  brush: LogHistogramSelection | null,
  newestFirst: boolean,
  t: TFunction,
) {
  const rawLines = useMemo(() => {
    const split = content ? content.split("\n") : [];
    return clearedOffset > 0 ? split.slice(clearedOffset) : split;
  }, [content, clearedOffset]);

  const allEntries = useMemo(() => parseLogEntries(rawLines, activeName, mtime, t), [rawLines, activeName, mtime, t]);
  const rangedEntries = useMemo(() => filterEntriesByRange(allEntries, range), [allEntries, range]);
  const queryFiltered = useMemo(
    () => filterEntriesByQuery(rangedEntries, q, searchOptions),
    [rangedEntries, q, searchOptions],
  );
  const matchedEntries = queryFiltered.entries;

  const visibleEntries = useMemo(() => {
    const filtered = matchedEntries.filter(
      (entry) =>
        !hiddenLevels.includes(entry.viewerLevel) &&
        (!brush || (entry.epochMs >= brush.start && entry.epochMs <= brush.end)),
    );
    return newestFirst ? filtered.slice().reverse() : filtered;
  }, [matchedEntries, hiddenLevels, brush, newestFirst]);

  const histogramBuckets = useMemo(() => buildHistogramBuckets(matchedEntries, 120), [matchedEntries]);
  const logLines = useMemo(() => toLogViewerLines(visibleEntries), [visibleEntries]);
  const patterns = useMemo(() => buildPatternStats(visibleEntries), [visibleEntries]);
  const kpis = useMemo(() => buildLogKpis(visibleEntries, patterns), [visibleEntries, patterns]);

  const matchedRaw = useMemo(() => matchedEntries.map((e) => e.raw), [matchedEntries]);
  const sess = useMemo(() => readSession(matchedRaw), [matchedRaw]);
  const counts = useMemo(() => countLevels(matchedRaw), [matchedRaw]);
  const readBytes = useMemo(() => (content ? new TextEncoder().encode(content).length : 0), [content]);
  const firstTs = useMemo(() => findFirstTimestamp(matchedRaw), [matchedRaw]);

  return {
    allEntries,
    matchedEntries,
    visibleEntries,
    histogramBuckets,
    logLines,
    patterns,
    kpis,
    regexError: queryFiltered.regexError,
    highlightTerms: queryFiltered.terms,
    sess,
    counts,
    readBytes,
    firstTs,
  };
}

function useLogActions(params: {
  content: string;
  activeName: string;
  tailName: string | null;
  mountedRef: { current: boolean };
  visibleEntries: readonly ParsedLogEntry[];
  visibleMatchIds: readonly number[];
  activeMatchIdx: number;
  siblingIndex: number;
  sameLevelEntries: readonly ParsedLogEntry[];
  t: TFunction;
  setHiddenLevels: React.Dispatch<React.SetStateAction<LogLevel[]>>;
  setQ: React.Dispatch<React.SetStateAction<string>>;
  setBrush: React.Dispatch<React.SetStateAction<LogHistogramSelection | null>>;
  setFollow: React.Dispatch<React.SetStateAction<boolean>>;
  setSelectedId: React.Dispatch<React.SetStateAction<number | null>>;
  setAroundOpen: React.Dispatch<React.SetStateAction<boolean>>;
  setActiveMatchIdx: React.Dispatch<React.SetStateAction<number>>;
  setClearedOffset: React.Dispatch<React.SetStateAction<number>>;
  setExportOpen: React.Dispatch<React.SetStateAction<boolean>>;
  setTip: React.Dispatch<React.SetStateAction<string | null>>;
}) {
  const {
    content,
    activeName,
    tailName,
    mountedRef,
    visibleEntries,
    visibleMatchIds,
    activeMatchIdx,
    siblingIndex,
    sameLevelEntries,
    t,
    setHiddenLevels,
    setQ,
    setBrush,
    setFollow,
    setSelectedId,
    setAroundOpen,
    setActiveMatchIdx,
    setClearedOffset,
    setExportOpen,
    setTip,
  } = params;

  const toggleLevel = useCallback(
    (level: LogLevel) => {
      setHiddenLevels((prev) => (prev.includes(level) ? prev.filter((item) => item !== level) : [...prev, level]));
    },
    [setHiddenLevels],
  );

  const resetFilters = useCallback(() => {
    setQ("");
    setBrush(null);
    setHiddenLevels([]);
  }, [setQ, setBrush, setHiddenLevels]);

  const addToken = useCallback(
    (token: string) => {
      setQ((prev) => `${prev.trim()} ${token}`.trim());
    },
    [setQ],
  );

  const selectEntry = useCallback(
    (id: number | null) => {
      setSelectedId(id);
      if (id === null) setAroundOpen(false);
    },
    [setSelectedId, setAroundOpen],
  );

  const selectSibling = useCallback(
    (delta: -1 | 1) => {
      if (siblingIndex < 0) return;
      const target = sameLevelEntries[siblingIndex + delta];
      if (target) {
        setSelectedId(target.id);
        setAroundOpen(false);
      }
    },
    [siblingIndex, sameLevelEntries, setSelectedId, setAroundOpen],
  );

  const jumpMatch = useCallback(
    (delta: -1 | 1) => {
      if (visibleMatchIds.length === 0) return;
      const nextIdx = (activeMatchIdx + delta + visibleMatchIds.length) % visibleMatchIds.length;
      setActiveMatchIdx(nextIdx);
      setSelectedId(visibleMatchIds[nextIdx]);
    },
    [activeMatchIdx, visibleMatchIds, setActiveMatchIdx, setSelectedId],
  );

  const clearView = useCallback(() => {
    const total = content ? content.split("\n").length : 0;
    setClearedOffset(total);
    setSelectedId(null);
    setTip(t("local-llm.logs.tip.cleared"));
  }, [content, t, setClearedOffset, setSelectedId, setTip]);

  const handleBrushChange = useCallback(
    (next: LogHistogramSelection | null) => {
      setBrush(next);
      if (next) setFollow(false);
    },
    [setBrush, setFollow],
  );

  const copyPathFailed = useCallback(
    (value: string) => setTip(t("local-llm.logs.tip.copy-failed", { path: sanitizeDisplayText(value) })),
    [t, setTip],
  );

  const confirmExport = useCallback(() => {
    const exportLines = visibleEntries.map((e) => e.raw);
    triggerSanitizedDownload(exportLines, activeName, exportLines.length, t);
    setExportOpen(false);
    setTip(t("local-llm.logs.export.done", { count: exportLines.length }));
  }, [visibleEntries, activeName, t, setExportOpen, setTip]);

  const openInTerminal = useCallback(async () => {
    if (!tailName) return;
    try {
      const outcome = await tailLogInTerminal(tailName);
      if (outcome.status === "done" && mountedRef.current) setTip(t("local-llm.logs.tip.terminal"));
    } catch (e) {
      if (mountedRef.current) setTip(failureText(e, t));
    }
  }, [tailName, mountedRef, t, setTip]);

  return {
    toggleLevel,
    resetFilters,
    addToken,
    selectEntry,
    selectSibling,
    jumpMatch,
    clearView,
    handleBrushChange,
    copyPathFailed,
    confirmExport,
    openInTerminal,
  };
}

export function useLogTail(model: string | undefined, t: TFunction) {
  const [follow, setFollow] = useState(false);
  const [newestFirst, setNewestFirst] = useState(true);
  const [q, setQ] = useState("");
  const [lines, setLines] = useState(300);
  const [range, setRange] = useState<LogTimeRange>("all");
  const [view, setView] = useState<LogViewMode>("list");
  const [hiddenLevels, setHiddenLevels] = useState<LogLevel[]>([]);
  const [brush, setBrush] = useState<LogHistogramSelection | null>(null);
  const [wrap, setWrap] = useState(false);
  const [density, setDensity] = useState<LogViewerDensity>("table");
  const [searchOptions, setSearchOptions] = useState<LogSearchOptions>({
    caseSensitive: false,
    wholeWord: false,
    useRegex: false,
  });
  const [activeMatchIdx, setActiveMatchIdx] = useState(0);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [aroundOpen, setAroundOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [clearedOffset, setClearedOffset] = useState(0);
  const [tip, setTip] = useState<string | null>(null);

  const resetCleared = useCallback(() => setClearedOffset(0), []);
  const src = useLogSourceFetching(model, follow, lines, resetCleared);

  const selectFile = useCallback(
    (nextName: string) => {
      setClearedOffset(0);
      setSelectedId(null);
      setBrush(null);
      setActiveMatchIdx(0);
      src.setName(nextName);
    },
    [src],
  );

  const changeLines = useCallback((nextLines: number) => {
    setClearedOffset(0);
    setSelectedId(null);
    setBrush(null);
    setLines(nextLines);
  }, []);

  const changeQuery = useCallback((nextQuery: string) => {
    setActiveMatchIdx(0);
    setQ(nextQuery);
  }, []);

  const changeSearchOptions = useCallback((updater: React.SetStateAction<LogSearchOptions>) => {
    setActiveMatchIdx(0);
    setSearchOptions(updater);
  }, []);

  const derived = useLogDerivedState(
    src.content,
    clearedOffset,
    src.name,
    src.meta?.mtime ?? null,
    range,
    q,
    searchOptions,
    hiddenLevels,
    brush,
    newestFirst,
    t,
  );

  const visibleMatchIds = useMemo(() => {
    if (!q.trim() || derived.highlightTerms.length === 0) return [];
    return derived.visibleEntries.map((e) => e.id);
  }, [q, derived.highlightTerms.length, derived.visibleEntries]);

  const clearBrush = useCallback(() => setBrush(null), []);
  const viewerReady = !src.loading || derived.logLines.length > 0;
  useFollowScrollSync(follow, newestFirst, view, derived.logLines.length, viewerReady, setFollow, clearBrush);

  const selectedEntry: ParsedLogEntry | null = useMemo(
    () => (selectedId === null ? null : (derived.allEntries.find((e) => e.id === selectedId) ?? null)),
    [derived.allEntries, selectedId],
  );
  const sameLevelEntries = useMemo(
    () => (selectedEntry ? derived.visibleEntries.filter((e) => e.viewerLevel === selectedEntry.viewerLevel) : []),
    [derived.visibleEntries, selectedEntry],
  );
  const siblingIndex = useMemo(
    () => (selectedEntry ? sameLevelEntries.findIndex((e) => e.id === selectedEntry.id) : -1),
    [sameLevelEntries, selectedEntry],
  );

  const actions = useLogActions({
    content: src.content,
    activeName: src.name,
    tailName: src.tailNames.get(src.name) ?? null,
    mountedRef: src.mountedRef,
    visibleEntries: derived.visibleEntries,
    visibleMatchIds,
    activeMatchIdx,
    siblingIndex,
    sameLevelEntries,
    t,
    setHiddenLevels,
    setQ,
    setBrush,
    setFollow,
    setSelectedId,
    setAroundOpen,
    setActiveMatchIdx,
    setClearedOffset,
    setExportOpen,
    setTip,
  });

  return {
    files: src.files,
    canOpenInTerminal: Boolean(src.tailNames.get(src.name)),
    mine: src.mine,
    name: src.name,
    setName: selectFile,
    content: src.content,
    err: src.err && sentence(t, src.err, null, src.err),
    loading: src.loading,
    appendedCount: src.appendedCount,
    path: sanitizeDisplayText(src.path),
    meta: src.meta,
    load: src.load,
    follow,
    setFollow,
    newestFirst,
    setNewestFirst,
    q,
    setQ: changeQuery,
    addToken: actions.addToken,
    lines,
    setLines: changeLines,
    range,
    setRange,
    view,
    setView,
    hiddenLevels,
    toggleLevel: actions.toggleLevel,
    setHiddenLevels,
    resetFilters: actions.resetFilters,
    brush,
    setBrush: actions.handleBrushChange,
    wrap,
    setWrap,
    density,
    setDensity,
    searchOptions,
    setSearchOptions: changeSearchOptions,
    activeMatchIdx,
    visibleMatchIds,
    jumpMatch: actions.jumpMatch,
    selectedId,
    selectedEntry,
    siblingIndex,
    sameLevelCount: sameLevelEntries.length,
    selectEntry: actions.selectEntry,
    selectSibling: actions.selectSibling,
    aroundOpen,
    setAroundOpen,
    exportOpen,
    setExportOpen,
    confirmExport: actions.confirmExport,
    clearView: actions.clearView,
    tip,
    setTip,
    copyPathFailed: actions.copyPathFailed,
    openInTerminal: actions.openInTerminal,
    ...derived,
  };
}
