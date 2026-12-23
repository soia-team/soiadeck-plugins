import {
  AreaChart,
  Card,
  EmptyState,
  HStack,
  Icon,
  KeyValueList,
  MonitorFrame,
  Skeleton,
  StatusWord,
  Text,
} from "@soiadeck/ui-system-ts";
import { colorVars } from "@soiadeck/ui-system-ts/tokens.stylex";
import { usePluginMessages } from "../../i18n";
import { NetErrorRow } from "./NetErrorRow";
import { clock, fmtBytes, fmtRate, jitterVerdict, pickTicks } from "./net-format";
import { RANGES, type NetworkData } from "./use-network-data";

const VERDICT_TONE = { ok: "ok", warn: "warn", bad: "danger", na: "neutral" } as const;

export function NetChartsSection({ data }: { data: NetworkData }) {
  const { t, locale } = usePluginMessages();
  const { n, isLive, hist, histErr, loadingHist, range, hours, liveMin, liveSeries, liveAgg, apps } = data;
  const rangeLabel = t(RANGES[range][0]);
  const ticks = isLive
    ? pickTicks(liveSeries, (p) => clock(p.ts), 3)
    : pickTicks(hist?.points ?? [], (p) => clock(p.ts));
  const times = isLive ? liveSeries.map((p) => clock(p.ts)) : (hist?.points ?? []).map((p) => clock(p.ts));
  const series = isLive
    ? [
        { label: t("local-network.network.chart.down"), color: colorVars["--color-accent"], values: liveSeries.map((p) => p.down_kbps) },
        { label: t("local-network.network.chart.up"), color: colorVars["--color-success"], values: liveSeries.map((p) => p.up_kbps) },
      ]
    : [
        { label: t("local-network.network.chart.down_avg"), color: colorVars["--color-accent"], values: (hist?.points ?? []).map((p) => p.down_avg) },
        { label: t("local-network.network.chart.up_avg"), color: colorVars["--color-success"], values: (hist?.points ?? []).map((p) => p.up_avg) },
      ];
  const verdict = hist ? jitterVerdict(hist, t) : null;
  const legend = (
    <>
      {t("local-network.network.rate.legend_peak")} {fmtRate(isLive ? liveAgg.down.peak : hist?.peak_down_kbps)} /{" "}
      {fmtRate(isLive ? liveAgg.up.peak : hist?.peak_up_kbps)}
      {" · "}
      {t("local-network.network.rate.legend_avg")} {fmtRate(isLive ? liveAgg.down.avg : hist?.avg_down_kbps)} /{" "}
      {fmtRate(isLive ? liveAgg.up.avg : hist?.avg_up_kbps)}
    </>
  );
  // Collection that began inside the selected range is stated, never drawn as zero.
  const startedLate =
    hist?.collected_since != null && hist.collected_since - hist.from_ts > Math.max(hist.bucket_seconds * 2, 300)
      ? t("local-network.network.rate.since", {
          time: new Date(hist.collected_since * 1000).toLocaleString(locale, {
            month: "numeric",
            day: "numeric",
            hour: "2-digit",
            minute: "2-digit",
          }),
        })
      : null;
  const emptyChart = (
    <AreaChart
      series={[]}
      ariaLabel={t("local-network.network.rate.chart_label")}
      emptyMessage={null}
      legendStyle="board"
      legendSummary={legend}
    />
  );

  let rate;
  if (loadingHist && !isLive) {
    rate = (
      <>
        <Skeleton w="100%" h={190} r={10} />
        {emptyChart}
      </>
    );
  } else if (histErr && !isLive) {
    rate = <NetErrorRow error={histErr} onRetry={() => void data.loadHist(hours)} testId="net-hist-error" />;
  } else if (!isLive && hist && !hist.points.length) {
    rate = (
      <EmptyState
        isCompact
        icon={<Icon name="chart" size="lg" />}
        title={t("local-network.network.rate.empty.title")}
        description={t("local-network.network.rate.empty")}
        data-testid="net-rate-empty"
      />
    );
  } else {
    rate = (
      <AreaChart
        series={series}
        labels={ticks}
        times={times}
        ariaLabel={t("local-network.network.rate.chart_label")}
        legendStyle="board"
        legendSummary={legend}
      />
    );
  }

  const latPoints = hist?.latency_points ?? [];
  const latTicks = pickTicks(latPoints, (p) => clock(p.ts));
  let latency;
  if (isLive) {
    latency = (
      <Text as="div" type="supporting" color="secondary">
        {t("local-network.network.latency.live_empty", { value: n?.latency_ms == null ? "–" : `${n.latency_ms} ms` })}
      </Text>
    );
  } else if (loadingHist) {
    latency = <Skeleton w="100%" h={150} r={10} />;
  } else if (!latPoints.length) {
    latency = (
      <EmptyState isCompact icon={<Icon name="chart" size="lg" />} title={t("local-network.network.latency.empty")} data-testid="net-latency-empty" />
    );
  } else {
    latency = (
      <>
        <AreaChart
          height={150}
          series={[{ label: t("local-network.network.latency.series"), color: colorVars["--color-icon-purple"], values: latPoints.map((p) => p.ms_avg) }]}
          fmt={(v) => `${Math.round(v)} ms`}
          labels={latTicks}
          times={latPoints.map((p) => clock(p.ts))}
          ariaLabel={t("local-network.network.latency.chart_label")}
        />
        <HStack wrap="wrap" gap={4} data-testid="net-latency-foot">
          <Text as="span" type="supporting" color="secondary">
            {t("local-network.network.latency.min")} {hist?.latency_min_ms ?? "–"} ms
          </Text>
          <Text as="span" type="supporting" color="secondary">
            {t("local-network.network.latency.max")} {hist?.latency_max_ms ?? "–"} ms
          </Text>
          <Text
            as="span"
            type="supporting"
            color="secondary"
            title={t("local-network.network.latency.jitter_title", { avg: hist?.latency_avg_ms ?? "–", samples: hist?.latency_samples ?? 0 })}
          >
            {t("local-network.network.latency.jitter")} ±{hist?.latency_jitter_ms ?? "–"} ms
          </Text>
          {verdict ? (
            <Text as="span" title={verdict.why} data-testid="net-verdict">
              <StatusWord tone={VERDICT_TONE[verdict.cls]} label={verdict.label} />
            </Text>
          ) : null}
          <Text as="span" type="supporting" color="secondary">
            {t("local-network.network.latency.failed")} {hist?.probe_fail_total ?? 0} / {hist?.probe_total ?? 0}
          </Text>
        </HStack>
      </>
    );
  }

  const wan = apps?.totals.wan;
  const ifaceRows = [
    { label: t("local-network.network.iface.row_iface"), value: n?.interface ?? "–" },
    {
      label: t("local-network.network.iface.row_today_wan"),
      value: apps
        ? t("local-network.network.iface.today_wan_value", { down: fmtBytes(wan?.bytes_in), up: fmtBytes(wan?.bytes_out) })
        : "–",
    },
    isLive
      ? { label: t("local-network.network.iface.row_samples"), value: String(n?.samples ?? "–") }
      : {
          label: t("local-network.network.iface.row_range_ifaces"),
          value: hist ? t("local-network.network.iface.count", { count: hist.interfaces.length }) : "–",
        },
    ...(isLive ? [] : [{ label: t("local-network.network.iface.row_retention"), value: String(hist?.retention_days ?? "–") }]),
  ];

  return (
    <>
      <MonitorFrame.Section
        title={
          isLive
            ? t("local-network.network.rate.title_live", { range: rangeLabel })
            : t("local-network.network.rate.title_history", { range: rangeLabel })
        }
        hint={
          isLive
            ? t("local-network.network.rate.every_seconds", { seconds: n?.interval ?? 5 })
            : hist
              ? t("local-network.network.rate.buckets", { seconds: hist.bucket_seconds, count: hist.samples })
              : ""
        }
        data-testid="net-curve"
      >
        <Card data-testid="net-curve-card">
          {rate}
          <Text as="p" type="supporting" color="secondary" data-testid="net-rate-note">
            {t("local-network.network.rate.note")}
            {isLive
              ? ` ${t("local-network.network.rate.note_live", { minutes: liveMin, count: liveSeries.length })}`
              : ` ${t("local-network.network.rate.note_history")}`}
            {!isLive && startedLate ? ` ${startedLate}` : ""}
          </Text>
        </Card>
      </MonitorFrame.Section>
      <MonitorFrame.Section
        title={t("local-network.network.latency.title")}
        hint={
          isLive
            ? t("local-network.network.latency.switch_hint")
            : latPoints.length
              ? t("local-network.network.latency.buckets", { count: latPoints.length })
              : ""
        }
        data-testid="net-latency"
      >
        <Card data-testid="net-latency-card">{latency}</Card>
      </MonitorFrame.Section>
      <MonitorFrame.Section
        title={t("local-network.network.iface.title")}
        hint={t("local-network.network.iface.extra")}
        data-testid="net-iface"
      >
        <Card data-testid="net-iface-card">
          <KeyValueList items={ifaceRows} isLastDividerHidden />
          <Text as="p" type="supporting" color="secondary">
            {hist && hist.interfaces.length > 1
              ? t("local-network.network.iface.note_multi", { count: hist.interfaces.length })
              : t("local-network.network.iface.note")}
          </Text>
        </Card>
      </MonitorFrame.Section>
    </>
  );
}
