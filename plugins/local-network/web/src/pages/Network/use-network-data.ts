import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { onAppRefocus } from "@soiadeck/cache-core-ts";
import { classifyBridgeError } from "@soiadeck/client-sdk-ts";
import type { NetSample } from "../../types/dto";
import { refreshNetwork, useNetworkSlot } from "../../state/store";
import { usePluginMessages } from "../../i18n";
import {
  asNetworkError,
  fetchNetworkApps,
  fetchNetworkAppsHistory,
  fetchNetworkHistory,
  peekCachedProbe,
  probeNetwork,
  readCachedProbe,
} from "./api";
import { targetName } from "./labels";
import {
  cancelNetworkOp,
  canTriggerProbe,
  canTriggerRefresh,
  completeNetworkOp,
  createIdleNetworkOp,
  createNetworkOp,
  extractNetworkErrorCode,
  failNetworkOp,
  formatNetworkElapsedSeconds,
  isNetworkOpActive,
  resolveNetworkBannerState,
  timeoutNetworkOp,
  type NetworkOpState,
} from "./network-lifecycle";
import type { NetAppHistory, NetAppsResponse, NetworkHistoryResponse, ProbeResponse } from "./types";

export type Translate = ReturnType<typeof usePluginMessages>["t"];

export type RangeLabelKey =
  | "local-network.network.range.m1"
  | "local-network.network.range.m5"
  | "local-network.network.range.m10"
  | "local-network.network.range.h1"
  | "local-network.network.range.h6"
  | "local-network.network.range.h24"
  | "local-network.network.range.d7";

export const RANGES: Array<[RangeLabelKey, number, number]> = [
  ["local-network.network.range.m1", 0, 1],
  ["local-network.network.range.m5", 0, 5],
  ["local-network.network.range.m10", 0, 10],
  ["local-network.network.range.h1", 1, 0],
  ["local-network.network.range.h6", 6, 0],
  ["local-network.network.range.h24", 24, 0],
  ["local-network.network.range.d7", 168, 0],
];

export const RANGE_SHORT_KEYS = [
  "local-network.network.range_short.m1",
  "local-network.network.range_short.m5",
  "local-network.network.range_short.m10",
  "local-network.network.range_short.h1",
  "local-network.network.range_short.h6",
  "local-network.network.range_short.h24",
  "local-network.network.range_short.d7",
] as const;

export const DEFAULT_RANGE = 2;

export const HOUR_RANGE = 3;

const PROBE_TIMEOUT_MS = 35_000;
const REFRESH_TIMEOUT_MS = 15_000;

class NetworkTimeoutError extends Error {
  readonly code = "local-network.timeout";
  constructor() {
    super("timeout");
    this.name = "NetworkTimeoutError";
  }
}

function withTimeout<T>(promise: Promise<T>, timeoutMs: number): { promise: Promise<T>; cancel: () => void } {
  let timer: ReturnType<typeof setTimeout> | null = null;
  let settled = false;
  const wrapped = new Promise<T>((resolve, reject) => {
    timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      reject(new NetworkTimeoutError());
    }, timeoutMs);
    promise.then(
      (value) => {
        if (settled) return;
        settled = true;
        if (timer !== null) clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        if (settled) return;
        settled = true;
        if (timer !== null) clearTimeout(timer);
        reject(error);
      },
    );
  });
  return {
    promise: wrapped,
    cancel: () => {
      settled = true;
      if (timer !== null) clearTimeout(timer);
    },
  };
}

export type LiveAgg = {
  down: { peak: number | null; avg: number | null };
  up: { peak: number | null; avg: number | null };
};

function useNetworkApps() {
  const [apps, setApps] = useState<NetAppsResponse | null>(null);
  const [appsErr, setAppsErr] = useState<unknown>(null);
  const [appsLoading, setAppsLoading] = useState(true);
  const [appHist, setAppHist] = useState<NetAppHistory | null>(null);
  const [appHistOpen, setAppHistOpen] = useState(false);
  const [appHistAttempt, setAppHistAttempt] = useState(0);
  const mountedRef = useRef(true);
  const appsSeqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      appsSeqRef.current += 1;
    };
  }, []);

  const loadApps = useCallback(async (refresh = false) => {
    const seq = ++appsSeqRef.current;
    setAppsLoading(true);
    try {
      const next = await fetchNetworkApps(refresh);
      if (!mountedRef.current || seq !== appsSeqRef.current) return;
      setApps(next);
      setAppsErr(null);
    } catch (e) {
      if (!mountedRef.current || seq !== appsSeqRef.current) return;
      setAppsErr(e);
    } finally {
      if (mountedRef.current && seq === appsSeqRef.current) {
        setAppsLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadApps(false);
    const stopRefocus = onAppRefocus(() => void loadApps(false));
    return () => {
      stopRefocus();
    };
  }, [loadApps]);

  useEffect(() => {
    if (!appHistOpen || (appHist && !appHist.error)) return;
    let active = true;
    fetchNetworkAppsHistory(7)
      .then((next) => {
        if (active) setAppHist(next);
      })
      .catch((e) => {
        if (active) {
          setAppHist({ days: [], apps: [], since: "", until: "", error: (e as Error).message });
        }
      });
    return () => {
      active = false;
    };
  }, [appHistOpen, appHistAttempt]); // eslint-disable-line react-hooks/exhaustive-deps

  const retryAppHist = useCallback(() => {
    setAppHist(null);
    setAppHistAttempt((n) => n + 1);
  }, []);

  return {
    apps,
    appsErr,
    appsLoading,
    loadApps,
    appHist,
    setAppHist,
    retryAppHist,
    appHistOpen,
    toggleAppHist: () => setAppHistOpen((v) => !v),
  };
}

function useNetworkHistory(hours: number) {
  const [hist, setHist] = useState<NetworkHistoryResponse | null>(null);
  const [histErr, setHistErr] = useState<unknown>(null);
  const [loadingHist, setLoadingHist] = useState(hours > 0);
  const mountedRef = useRef(true);
  const histSeqRef = useRef(0);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      histSeqRef.current += 1;
    };
  }, []);

  const loadHist = useCallback(async (h: number) => {
    if (h === 0) return;
    const seq = ++histSeqRef.current;
    setLoadingHist(true);
    setHistErr(null);
    try {
      const next = await fetchNetworkHistory(h);
      if (!mountedRef.current || seq !== histSeqRef.current) return;
      setHist(next);
    } catch (e) {
      if (!mountedRef.current || seq !== histSeqRef.current) return;
      setHist(null);
      setHistErr(e);
    } finally {
      if (mountedRef.current && seq === histSeqRef.current) {
        setLoadingHist(false);
      }
    }
  }, []);

  useEffect(() => {
    if (hours === 0) {
      setLoadingHist(false);
      return;
    }
    void loadHist(hours);
    return () => {
      histSeqRef.current += 1;
    };
  }, [hours, loadHist]);

  return { hist, histErr, loadingHist, setLoadingHist, setHistErr, loadHist };
}

function initialProbeTrail(cached: ProbeResponse | null): Record<string, number[]> {
  if (!cached) return {};
  const next: Record<string, number[]> = {};
  for (const target of cached.targets) {
    if (target.ms != null) next[target.url] = [target.ms];
  }
  return next;
}

function useNetworkProbe(t: Translate) {
  const [probing, setProbing] = useState(false);
  const [probeOp, setProbeOp] = useState<NetworkOpState>(() => createIdleNetworkOp("probe"));
  const [probeMsg, setProbeMsg] = useState<string | null>(null);
  const [probe, setProbe] = useState<ProbeResponse | null>(() => peekCachedProbe());
  const [probeErr, setProbeErr] = useState<unknown>(null);
  const [probeAge, setProbeAge] = useState<number | null>(() => {
    const cached = peekCachedProbe();
    return cached ? Math.max(0, Math.round(Date.now() / 1000 - cached.checked_at)) : null;
  });

  const [probeTrail, setProbeTrail] = useState<Record<string, number[]>>(() => initialProbeTrail(peekCachedProbe()));
  const mountedRef = useRef(true);
  const probingRef = useRef(false);
  const probeSeqRef = useRef(0);
  const cancelTimerRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      probeSeqRef.current += 1;
      cancelTimerRef.current?.();
      cancelTimerRef.current = null;
      setProbeOp((prev) => cancelNetworkOp(prev, Date.now()));
    };
  }, []);

  const remember = useCallback((r: ProbeResponse) => {
    setProbeTrail((prev) => {
      const next = { ...prev };
      for (const target of r.targets) {
        if (target.ms != null) next[target.url] = [...(next[target.url] ?? []), target.ms].slice(-20);
      }
      return next;
    });
  }, []);

  const runProbe = useCallback(
    async (quiet: boolean) => {
      if (probingRef.current) return;
      const seq = ++probeSeqRef.current;
      const started = createNetworkOp("probe", Date.now());
      if (!quiet) {
        probingRef.current = true;
        setProbing(true);
        setProbeOp(started);
        setProbeErr(null);
        setProbeMsg(t("local-network.network.probe.running"));
      }
      cancelTimerRef.current?.();
      const timed = withTimeout(probeNetwork(), PROBE_TIMEOUT_MS);
      cancelTimerRef.current = timed.cancel;
      try {
        const r = await timed.promise;
        if (!mountedRef.current || seq !== probeSeqRef.current) return;
        setProbe(r);
        remember(r);
        setProbeErr(null);
        setProbeAge(Math.max(0, Math.round(Date.now() / 1000 - r.checked_at)));
        if (!quiet) {
          setProbeOp(completeNetworkOp(started, Date.now()));
          const ok = r.targets.filter((target) => target.ok);
          const bad = r.targets.filter((target) => !target.ok);
          setProbeMsg(
            t("local-network.network.probe.result_ok", { ok: ok.length, total: r.targets.length }) +
              (ok.length ? ` · ${ok.map((target) => `${targetName(t, target)} ${target.ms}ms`).join(" · ")}` : "") +
              (bad.length
                ? ` · ${t("local-network.network.probe.result_bad", {
                    names: bad.map((target) => targetName(t, target)).join(t("local-network.network.list_sep")),
                  })}`
                : ""),
          );
          void refreshNetwork();
        }
      } catch (e) {
        if (!mountedRef.current || seq !== probeSeqRef.current) return;
        setProbeErr(e);
        if (!quiet) {
          if (e instanceof NetworkTimeoutError) {
            setProbeOp(timeoutNetworkOp(started, Date.now()));
            setProbeMsg(t("local-network.network.probe.timeout"));
          } else {
            setProbeOp(failNetworkOp(started, Date.now(), extractNetworkErrorCode(e), (e as Error)?.message ?? ""));
            setProbeMsg(t("local-network.network.probe.failed"));
          }
        }
      } finally {
        cancelTimerRef.current?.();
        cancelTimerRef.current = null;
        if (!quiet) {
          probingRef.current = false;
          if (mountedRef.current && seq === probeSeqRef.current) {
            setProbing(false);
          }
        }
      }
    },
    [t, remember],
  );

  useEffect(() => {
    if (peekCachedProbe()) return;
    let active = true;
    void readCachedProbe().then((cached) => {
      if (!active || !cached) return;
      setProbe(cached);
      remember(cached);
      setProbeErr(null);
      setProbeAge(Math.max(0, Math.round(Date.now() / 1000 - cached.checked_at)));
    });
    return () => {
      active = false;
    };
  }, [remember]);

  useEffect(() => {
    const timer = setInterval(() => {
      setProbeAge((age) => (age === null ? null : age + 1));
    }, 1000);
    return () => clearInterval(timer);
  }, []);

  return { probe, probeErr, probeAge, probeTrail, probing, probeOp, setProbeOp, probeMsg, setProbeMsg, runProbe };
}

const PERMISSION_CODES = new Set([
  "permission.capability_denied",
  "resource.scope_denied",
  "auth.authentication_required",
]);

function useBrowserOnline(): boolean {
  const [online, setOnline] = useState(() => (typeof navigator === "undefined" ? true : navigator.onLine));
  useEffect(() => {
    if (typeof window === "undefined") return;
    const onUp = () => setOnline(true);
    const onDown = () => setOnline(false);
    window.addEventListener("online", onUp);
    window.addEventListener("offline", onDown);
    return () => {
      window.removeEventListener("online", onUp);
      window.removeEventListener("offline", onDown);
    };
  }, []);
  return online;
}

function isOfflineError(error: unknown): boolean {
  if (!error) return false;
  if (typeof error === "string") {
    return error.includes("client.request_no_response") || classifyBridgeError(new Error(error)).kind === "offline";
  }
  return classifyBridgeError(asNetworkError(error)).kind === "offline";
}

function isPermissionError(error: unknown): boolean {
  if (!error) return false;
  if (typeof error === "string") {
    return Array.from(PERMISSION_CODES).some((code) => error.includes(code));
  }
  const candidates = [error, asNetworkError(error)];
  for (const item of candidates) {
    if (!item || typeof item !== "object") continue;
    const status = (item as { status?: unknown }).status;
    if (status === 401 || status === 403) return true;
    const code = (item as { code?: unknown }).code;
    if (typeof code === "string" && PERMISSION_CODES.has(code)) return true;
    if (item instanceof Error && Array.from(PERMISSION_CODES).some((c) => item.message.includes(c))) {
      return true;
    }
  }
  return false;
}

export function useNetworkData() {
  const { t } = usePluginMessages();
  const browserOnline = useBrowserOnline();
  const live = useNetworkSlot();
  const [range, setRange] = useState(DEFAULT_RANGE);
  const [, hours, liveMin] = RANGES[range];
  const [refreshingAll, setRefreshingAll] = useState(false);
  const [refreshOp, setRefreshOp] = useState<NetworkOpState>(() => createIdleNetworkOp("refresh"));
  const [refreshedAt, setRefreshedAt] = useState<number | null>(null);
  const [clockNow, setClockNow] = useState(() => Date.now());
  const mountedRef = useRef(true);
  const refreshingRef = useRef(false);
  const refreshCancelRef = useRef<(() => void) | null>(null);
  const history = useNetworkHistory(hours);
  const apps = useNetworkApps();
  const probe = useNetworkProbe(t);
  const { loadHist, setLoadingHist, setHistErr } = history;
  const { setProbeMsg, setProbeOp } = probe;
  const { loadApps } = apps;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      refreshCancelRef.current?.();
      refreshCancelRef.current = null;
    };
  }, []);

  const anyActiveOp = isNetworkOpActive(probe.probeOp) || isNetworkOpActive(refreshOp);
  useEffect(() => {
    if (!anyActiveOp) return;
    setClockNow(Date.now());
    const id = setInterval(() => {
      if (mountedRef.current) setClockNow(Date.now());
    }, 1000);
    return () => clearInterval(id);
  }, [anyActiveOp]);

  const refreshAll = useCallback(async () => {
    if (refreshingRef.current) return;
    refreshingRef.current = true;
    const started = createNetworkOp("refresh", Date.now());
    setRefreshingAll(true);
    setRefreshOp(started);
    setProbeMsg(t("local-network.network.refresh.running"));
    refreshCancelRef.current?.();
    const timed = withTimeout(
      Promise.all([refreshNetwork(true), loadHist(hours), loadApps(true)]),
      REFRESH_TIMEOUT_MS,
    );
    refreshCancelRef.current = timed.cancel;
    try {
      await timed.promise;
      if (!mountedRef.current) return;
      setRefreshOp(completeNetworkOp(started, Date.now()));
      setProbeMsg(t("local-network.network.refresh.done"));
    } catch (e) {
      if (!mountedRef.current) return;
      if (e instanceof NetworkTimeoutError) {
        setRefreshOp(timeoutNetworkOp(started, Date.now()));
        setProbeMsg(t("local-network.network.refresh.timeout"));
      } else {
        setRefreshOp(failNetworkOp(started, Date.now(), extractNetworkErrorCode(e), (e as Error)?.message ?? ""));
        setProbeMsg(t("local-network.network.refresh.failed", { message: (e as Error).message }));
      }
    } finally {
      refreshCancelRef.current?.();
      refreshCancelRef.current = null;
      refreshingRef.current = false;
      if (mountedRef.current) {
        setRefreshingAll(false);
        setRefreshedAt(Date.now());
      }
    }
  }, [hours, loadApps, loadHist, setProbeMsg, t]);

  const retryConnection = useCallback(() => {
    setRefreshOp(createIdleNetworkOp("refresh"));
    setProbeOp(createIdleNetworkOp("probe"));
    void refreshNetwork(true);
    void loadApps(true);
    if (hours > 0) void loadHist(hours);
  }, [hours, loadApps, loadHist, setProbeOp]);

  const clearOpStatus = useCallback(() => {
    setProbeMsg(null);
    setProbeOp((prev) => (isNetworkOpActive(prev) ? prev : createIdleNetworkOp("probe")));
    setRefreshOp((prev) => (isNetworkOpActive(prev) ? prev : createIdleNetworkOp("refresh")));
  }, [setProbeMsg, setProbeOp]);

  const pickRange = useCallback(
    (i: number) => {
      if (range === i) return;
      setRange(i);
      const nextHours = RANGES[i][1];
      setLoadingHist(nextHours > 0);
      if (nextHours > 0) setHistErr(null);
    },
    [range, setLoadingHist, setHistErr],
  );

  const n = live.data;
  const isLive = hours === 0;

  const liveSeries = useMemo(() => {
    const all = n?.series ?? [];
    if (!isLive || liveMin <= 0) return all;
    const keep = Math.max(2, Math.ceil((liveMin * 60) / (n?.interval || 5)));
    return all.length > keep ? all.slice(-keep) : all;
  }, [n?.series, n?.interval, isLive, liveMin]);

  const liveAgg = useMemo<LiveAgg>(() => {
    const pick = (f: (p: NetSample) => number | null) => {
      const xs = liveSeries.map(f).filter((v): v is number => v != null);
      return xs.length
        ? { peak: Math.max(...xs), avg: xs.reduce((a, b) => a + b, 0) / xs.length }
        : { peak: null, avg: null };
    };
    return { down: pick((p) => p.down_kbps), up: pick((p) => p.up_kbps) };
  }, [liveSeries]);

  const badTargets = probe.probe ? probe.probe.targets.filter((target) => !target.ok) : [];
  const probeOk = probe.probe ? probe.probe.targets.length - badTargets.length : (n?.probe_ok ?? null);
  const probeTotal = probe.probe ? probe.probe.targets.length : (n?.probe_total ?? null);
  const effectiveProbeAge = probe.probeAge ?? n?.probe_age_sec ?? null;
  const offline = !browserOnline || isOfflineError(live.error);
  const noPerm = isPermissionError(live.error) || isPermissionError(apps.appsErr) || isPermissionError(probe.probeErr);
  const probeDisabled = !canTriggerProbe({ probing: probe.probing, offline, noPerm });
  const refreshDisabled = !canTriggerRefresh({ refreshing: refreshingAll, probing: probe.probing, offline, noPerm });
  const bannerState = resolveNetworkBannerState({
    offline,
    noPerm,
    probing: probe.probing,
    refreshing: refreshingAll,
    hasError: Boolean(live.error || n?.error || probe.probeErr || apps.appsErr || history.histErr),
    hasData: Boolean(n),
    hasInterface: Boolean(n?.interface),
    seriesCount: liveSeries.length,
  });
  const activeStart = isNetworkOpActive(probe.probeOp)
    ? probe.probeOp.startedAt
    : isNetworkOpActive(refreshOp)
      ? refreshOp.startedAt
      : null;
  const opElapsedSec = formatNetworkElapsedSeconds(activeStart, clockNow);

  return {
    live,
    n,
    range,
    hours,
    liveMin,
    isLive,
    hist: history.hist,
    histErr: history.histErr,
    loadingHist: history.loadingHist,
    loadHist,
    probe: probe.probe,
    probeErr: probe.probeErr,
    probeAge: effectiveProbeAge,
    probeTrail: probe.probeTrail,
    probing: probe.probing,
    probeOp: probe.probeOp,
    probeMsg: probe.probeMsg,
    setProbeMsg,
    refreshingAll,
    refreshOp,
    refreshedAt,
    opElapsedSec,
    bannerState,
    probeDisabled,
    refreshDisabled,
    runProbe: probe.runProbe,
    refreshAll,
    retryConnection,
    clearOpStatus,
    apps: apps.apps,
    appsErr: apps.appsErr,
    appsLoading: apps.appsLoading,
    loadApps,
    appHist: apps.appHist,
    setAppHist: apps.setAppHist,
    retryAppHist: apps.retryAppHist,
    appHistOpen: apps.appHistOpen,
    toggleAppHist: apps.toggleAppHist,
    pickRange,
    liveSeries,
    liveAgg,
    badTargets,
    probeOk,
    probeTotal,
    offline,
    noPerm,
  };
}

export type NetworkData = ReturnType<typeof useNetworkData>;
