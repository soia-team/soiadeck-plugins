import type { MetricCardProps, MetricCardStat, MetricCardTone } from "@soiadeck/ui-system-ts";
import type { NetworkData, Translate } from "./use-network-data";
import { fmtBytes, fmtRate, jitterVerdict, kbToKBs, splitBytes, splitRate } from "./net-format";

export type NetMetricKey = "down" | "up" | "latency" | "reach" | "wan" | "local";

export interface NetMetric {
  key: NetMetricKey;
  tone: MetricCardTone;
  icon: MetricCardProps["icon"];
  label: string;
  sub: string;
  value: string;
  unit?: string;
  tail?: string;
  badge?: string;
  stats: MetricCardStat[];
  points: number[];
}

const DASH = "\u2014";

const DOMESTIC_MARK = "\u56fd\u5185";

const NAME_SUFFIX = /\uff08.*/;

interface Ctx {
  d: NetworkData;
  t: Translate;
  appsOk: boolean;
  wanIn: string;
  wanOut: string;
  cur: { down_kbps: number | null; up_kbps: number | null } | null;
  today: string;
  peak: string;
  avg: string;
  ratePoints: (k: "down" | "up") => number[];
}

function makeCtx(d: NetworkData, t: Translate): Ctx {
  const { n, isLive, hist, liveSeries, apps, appsErr } = d;
  const appsOk = apps != null && !appsErr;
  const wan = apps?.totals?.wan;
  const liveOk = n != null && !d.live.error && !n.error;
  return {
    d,
    t,
    appsOk,
    wanIn: appsOk ? fmtBytes(wan?.bytes_in) : DASH,
    wanOut: appsOk ? fmtBytes(wan?.bytes_out) : DASH,
    cur: liveOk ? n.current : null,
    today: t("local-network.network.metric.today"),
    peak: t("local-network.network.rate.legend_peak"),
    avg: t("local-network.network.rate.legend_avg"),
    ratePoints: (k) =>
      isLive
        ? liveSeries.map((p) => (k === "down" ? p.down_kbps : p.up_kbps) ?? 0)
        : (hist?.points ?? []).map((p) => (k === "down" ? p.down_avg : p.up_avg)),
  };
}

function rateMetric(c: Ctx, k: "down" | "up"): NetMetric {
  const { d, t, cur, today, peak, avg } = c;
  const { isLive, hist, liveAgg } = d;
  const now = cur?.[k === "down" ? "down_kbps" : "up_kbps"];
  const peakV = isLive ? liveAgg[k].peak : hist?.[k === "down" ? "peak_down_kbps" : "peak_up_kbps"];
  const avgV = isLive ? liveAgg[k].avg : hist?.[k === "down" ? "avg_down_kbps" : "avg_up_kbps"];
  const todayV = k === "down" ? c.wanIn : c.wanOut;
  const [num, unit] = splitRate(now);
  const label = t(k === "down" ? "local-network.network.chart.down" : "local-network.network.chart.up");
  return {
    key: k,
    tone: k === "down" ? "cyan" : "violet",
    icon: "swap",
    label,
    sub: cur
      ? t("local-network.network.metric.current_rate", { rate: kbToKBs(now) })
      : t("local-network.network.metric.live_unreadable"),
    value: num,
    unit: unit || undefined,
    stats: [
      { label: peak, value: fmtRate(peakV) },
      { label: avg, value: fmtRate(avgV) },
      { label: today, value: todayV },
    ],
    points: c.ratePoints(k),
  };
}

function latencyMetric(c: Ctx): NetMetric {
  const { d, t } = c;
  const { n, isLive, hist } = d;
  const verdict = hist ? jitterVerdict(hist, t) : null;
  const histLat = !isLive && hist ? hist : null;
  const ms = (v: number | null | undefined, prefix = "") => (v == null ? "–" : `${prefix}${v} ms`);
  const probed =
    n?.probe_age_sec != null
      ? t("local-network.network.now.probed_ago", { seconds: n.probe_age_sec })
      : t("local-network.network.now.never_probed");
  const stats = [
    { label: t("local-network.network.latency.min"), value: ms(histLat?.latency_min_ms) },
    { label: t("local-network.network.latency.max"), value: ms(histLat?.latency_max_ms) },
    { label: t("local-network.network.latency.jitter"), value: ms(histLat?.latency_jitter_ms, "±") },
  ];
  return {
    key: "latency",
    tone: "green",
    icon: "clock",
    label: t("local-network.network.metric.latency"),
    sub: `${probed}${histLat?.latency_avg_ms != null ? t("local-network.network.now.range_avg", { ms: histLat.latency_avg_ms }) : ""}`,
    value: n?.latency_ms == null ? "–" : String(n.latency_ms),
    unit: n?.latency_ms == null ? undefined : "ms",
    tail: histLat ? verdict?.label : isLive ? t("local-network.network.latency.switch_hint") : undefined,
    stats,
    points: histLat ? histLat.latency_points.map((p) => p.ms_avg) : [],
  };
}

function reachMetric(c: Ctx): NetMetric {
  const { d, t } = c;
  const { isLive, hist, probe, probeOk, probeTotal, badTargets } = d;
  const dom = probe ? probe.targets.filter((x) => x.name.includes(DOMESTIC_MARK)) : [];
  const ovs = probe ? probe.targets.filter((x) => !x.name.includes(DOMESTIC_MARK)) : [];
  const ratio = (xs: typeof dom) => (probe ? `${xs.filter((x) => x.ok).length}/${xs.length}` : "–");
  const failRate =
    !isLive && hist && hist.probe_total ? `${Math.round((hist.probe_fail_total / hist.probe_total) * 100)}%` : "–";
  const badNames = badTargets.map((x) => x.name.replace(NAME_SUFFIX, "")).join(t("local-network.network.list_sep"));
  return {
    key: "reach",
    tone: "amber",
    icon: "pulse",
    label: t("local-network.network.now.reachability"),
    sub: probe
      ? t("local-network.network.metric.reach_sub", { count: probe.targets.length })
      : d.probeErr
        ? t("local-network.network.metric.probe_failed")
        : d.probing
          ? t("local-network.network.probe.busy")
          : probeTotal != null
            ? t("local-network.network.metric.reach_sub", { count: probeTotal })
            : t("local-network.network.now.never_probed"),
    value: probeTotal == null ? "–" : String(probeOk),
    unit: probeTotal == null ? undefined : `/ ${probeTotal} ${t("local-network.network.probe.ok")}`,
    badge: badTargets.length ? `${badNames} ${t("local-network.network.probe.unreachable")}` : undefined,
    stats: [
      { label: t("local-network.network.apps.domestic"), value: ratio(dom) },
      { label: t("local-network.network.apps.abroad"), value: ratio(ovs) },
      { label: t("local-network.network.probe.fail_rate"), value: failRate },
    ],
    points: probe ? probe.targets.map((x) => x.ms ?? 0) : [],
  };
}

function wanMetric(c: Ctx): NetMetric {
  const { d, t, appsOk, wanIn, wanOut } = c;
  const { n, apps } = d;
  const rt = apps?.region_totals;
  const regionTotal = Math.max(1, (rt?.cn ?? 0) + (rt?.ov ?? 0) + (rt?.unknown ?? 0));
  const pct = (v: number | undefined) => (appsOk ? `${Math.round(((v ?? 0) / regionTotal) * 100)}%` : "–");
  const hasGeo = Boolean(apps?.geoip?.ready || (rt && (rt.cn > 0 || rt.ov > 0)));
  const wanRows = (apps?.apps ?? []).filter((a) => a.link === "wan");
  const [num, unit] = appsOk ? splitBytes(apps?.wan_total ?? 0) : ["–", ""];
  const appCount = appsOk ? String(apps?.totals?.wan?.apps ?? wanRows.length) : "–";
  const apps0 = t("local-network.network.metric.apps");
  return {
    key: "wan",
    tone: "pink",
    icon: "globe",
    label: t("local-network.network.apps.wan"),
    sub: t("local-network.network.metric.wan_sub", { iface: apps?.ifaces?.[0]?.iface ?? n?.interface ?? "–" }),
    value: num,
    unit: unit || undefined,
    stats: hasGeo
      ? [
          { label: t("local-network.network.apps.domestic"), value: pct(rt?.cn), dot: "cyan" },
          { label: t("local-network.network.apps.abroad"), value: pct(rt?.ov), dot: "violet" },
          { label: t("local-network.network.apps.unknown"), value: pct(rt?.unknown) },
        ]
      : [
          { label: apps0, value: appCount },
          { label: t("local-network.network.apps.upload"), value: wanOut },
          { label: t("local-network.network.apps.download"), value: wanIn },
        ],
    points: c.ratePoints("down"),
  };
}

function localMetric(c: Ctx): NetMetric {
  const { d, t, appsOk } = c;
  const { apps } = d;
  const locRows = (apps?.apps ?? []).filter((a) => a.link === "local").sort((a, b) => b.local_total - a.local_total);
  const locT = apps?.totals?.local;
  const [num, unit] = appsOk ? splitBytes((locT?.bytes_in ?? 0) + (locT?.bytes_out ?? 0)) : ["–", ""];
  return {
    key: "local",
    tone: "cyan",
    icon: "plug",
    label: t("local-network.network.apps.loopback"),
    sub: t("local-network.network.metric.local_sub"),
    value: num,
    unit: unit || undefined,
    stats: [
      { label: t("local-network.network.metric.apps"), value: appsOk ? String(locT?.apps ?? locRows.length) : "–" },
      ...[0, 1].map((i) => ({
        label: locRows[i]?.app ?? DASH,
        value: locRows[i] ? fmtBytes(locRows[i].local_total) : DASH,
      })),
    ],
    points: c.ratePoints("up"),
  };
}

export function buildNetMetrics(d: NetworkData, t: Translate): NetMetric[] {
  const c = makeCtx(d, t);
  return [rateMetric(c, "down"), rateMetric(c, "up"), latencyMetric(c), reachMetric(c), wanMetric(c), localMetric(c)];
}
