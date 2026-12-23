import { useCallback, useEffect, useMemo, useState } from "react";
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

export type LiveAgg = {
  down: { peak: number | null; avg: number | null };
  up: { peak: number | null; avg: number | null };
};

function useNetworkApps() {
  const [apps, setApps] = useState<NetAppsResponse | null>(null);
  const [appsErr, setAppsErr] = useState<unknown>(null);
  const [appHist, setAppHist] = useState<NetAppHistory | null>(null);
  const [appHistOpen, setAppHistOpen] = useState(false);

  const loadApps = useCallback(async (refresh = false) => {
    try {
      setApps(await fetchNetworkApps(refresh));
      setAppsErr(null);
    } catch (e) {
      setAppsErr(e);
    }
  }, []);

  useEffect(() => {
    let active = true;
    const pull = () =>
      fetchNetworkApps()
        .then((next) => {
          if (!active) return;
          setApps(next);
          setAppsErr(null);
        })
        .catch((e) => {
          if (active) setAppsErr(e);
        });
    void pull();
    const stopRefocus = onAppRefocus(() => void pull());
    return () => {
      active = false;
      stopRefocus();
    };
  }, []);

  useEffect(() => {
    if (!appHistOpen || appHist) return;
    fetchNetworkAppsHistory(7)
      .then(setAppHist)
      .catch((e) => setAppHist({ days: [], apps: [], since: "", until: "", error: (e as Error).message }));
  }, [appHistOpen, appHist]);

  return { apps, appsErr, loadApps, appHist, setAppHist, appHistOpen, toggleAppHist: () => setAppHistOpen((v) => !v) };
}

function useNetworkHistory(hours: number) {
  const [hist, setHist] = useState<NetworkHistoryResponse | null>(null);
  const [histErr, setHistErr] = useState<unknown>(null);
  const [loadingHist, setLoadingHist] = useState(hours > 0);

  const loadHist = useCallback(async (h: number) => {
    if (h === 0) return;
    setLoadingHist(true);
    setHistErr(null);
    try {
      setHist(await fetchNetworkHistory(h));
    } catch (e) {
      setHist(null);
      setHistErr(e);
    } finally {
      setLoadingHist(false);
    }
  }, []);

  useEffect(() => {
    if (hours === 0) return;
    let active = true;
    fetchNetworkHistory(hours)
      .then((next) => {
        if (!active) return;
        setHist(next);
        setHistErr(null);
        setLoadingHist(false);
      })
      .catch((e) => {
        if (!active) return;
        setHist(null);
        setHistErr(e);
        setLoadingHist(false);
      });
    return () => {
      active = false;
    };
  }, [hours]);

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
  const [probeMsg, setProbeMsg] = useState<string | null>(null);
  const [probe, setProbe] = useState<ProbeResponse | null>(() => peekCachedProbe());
  const [probeErr, setProbeErr] = useState<unknown>(null);
  const [probeAge, setProbeAge] = useState<number | null>(() => {
    const cached = peekCachedProbe();
    return cached ? Math.max(0, Math.round(Date.now() / 1000 - cached.checked_at)) : null;
  });

  const [probeTrail, setProbeTrail] = useState<Record<string, number[]>>(() => initialProbeTrail(peekCachedProbe()));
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
      if (!quiet) {
        setProbing(true);

        setProbeMsg(t("local-network.network.probe.running"));
      }
      try {
        const r = await probeNetwork();
        setProbe(r);
        remember(r);
        setProbeErr(null);
        setProbeAge(Math.max(0, Math.round(Date.now() / 1000 - r.checked_at)));
        if (!quiet) {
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
          refreshNetwork();
        }
      } catch (e) {
        setProbeErr(e);
        if (!quiet) setProbeMsg(t("local-network.network.probe.failed"));
      } finally {
        if (!quiet) setProbing(false);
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

  return { probe, probeErr, probeAge, probeTrail, probing, probeMsg, setProbeMsg, runProbe };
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
  const [refreshedAt, setRefreshedAt] = useState<number | null>(null);
  const history = useNetworkHistory(hours);
  const apps = useNetworkApps();
  const probe = useNetworkProbe(t);
  const { loadHist, setLoadingHist, setHistErr } = history;
  const { setProbeMsg } = probe;
  const { loadApps } = apps;

  const refreshAll = useCallback(async () => {
    setRefreshingAll(true);
    setProbeMsg(t("local-network.network.refresh.running"));
    try {
      await Promise.all([refreshNetwork(true), loadHist(hours), loadApps(true)]);
      setProbeMsg(t("local-network.network.refresh.done"));
    } catch (e) {
      setProbeMsg(t("local-network.network.refresh.failed", { message: (e as Error).message }));
    } finally {
      setRefreshingAll(false);
      setRefreshedAt(Date.now());
    }
  }, [hours, loadApps, loadHist, setProbeMsg, t]);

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
    probeMsg: probe.probeMsg,
    setProbeMsg,
    refreshingAll,
    refreshedAt,
    runProbe: probe.runProbe,
    refreshAll,
    apps: apps.apps,
    appsErr: apps.appsErr,
    loadApps,
    appHist: apps.appHist,
    setAppHist: apps.setAppHist,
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
