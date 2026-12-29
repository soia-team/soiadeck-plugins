import { AreaChart, Button, Card, EmptyState, Icon, KeyValueList, MonitorFrame, Skeleton, Text } from "@soiadeck/ui-system-ts";
import { colorVars } from "@soiadeck/ui-system-ts/tokens.stylex";
import { usePluginMessages } from "../../i18n";
import { NetErrorRow } from "./NetErrorRow";
import { NetLatency } from "./NetLatency";
import { clock, fmtBytes, fmtRate, pickTicks } from "./net-format";
import { RANGES, type NetworkData, type Translate } from "./use-network-data";

/** Collection that began inside the selected range is stated, never drawn as zero. */
function lateStartNote(hist: NetworkData["hist"], locale: string, t: Translate): string | null {
  if (hist?.collected_since == null || hist.collected_since - hist.from_ts <= Math.max(hist.bucket_seconds * 2, 300)) {
    return null;
  }
  return t("local-network.network.rate.since", {
    time: new Date(hist.collected_since * 1000).toLocaleString(locale, {
      month: "numeric",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }),
  });
}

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
        {
          label: t("local-network.network.chart.down"),
          color: colorVars["--color-accent"],
          values: liveSeries.map((p) => p.down_kbps),
        },
        {
          label: t("local-network.network.chart.up"),
          color: colorVars["--color-success"],
          values: liveSeries.map((p) => p.up_kbps),
        },
      ]
    : [
        {
          label: t("local-network.network.chart.down_avg"),
          color: colorVars["--color-accent"],
          values: (hist?.points ?? []).map((p) => p.down_avg),
        },
        {
          label: t("local-network.network.chart.up_avg"),
          color: colorVars["--color-success"],
          values: (hist?.points ?? []).map((p) => p.up_avg),
        },
      ];
  const legend = (
    <>
      {t("local-network.network.rate.legend_peak")} {fmtRate(isLive ? liveAgg.down.peak : hist?.peak_down_kbps)} /{" "}
      {fmtRate(isLive ? liveAgg.up.peak : hist?.peak_up_kbps)}
      {" · "}
      {t("local-network.network.rate.legend_avg")} {fmtRate(isLive ? liveAgg.down.avg : hist?.avg_down_kbps)} /{" "}
      {fmtRate(isLive ? liveAgg.up.avg : hist?.avg_up_kbps)}
    </>
  );
  const startedLate = lateStartNote(hist, locale, t);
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
        actions={
          <Button
            size="sm"
            variant="secondary"
            onClick={() => void data.loadHist(hours)}
            disabled={loadingHist}
            data-testid="net-rate-empty-retry"
          >
            {t("local-network.network.action.retry")}
          </Button>
        }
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
  const wan = apps?.totals.wan;
  const ifaceRows = [
    { label: t("local-network.network.iface.row_iface"), value: n?.interface ?? "–" },
    {
      label: t("local-network.network.iface.row_today_wan"),
      value: apps
        ? t("local-network.network.iface.today_wan_value", {
            down: fmtBytes(wan?.bytes_in),
            up: fmtBytes(wan?.bytes_out),
          })
        : "–",
    },
    isLive
      ? { label: t("local-network.network.iface.row_samples"), value: String(n?.samples ?? "–") }
      : {
          label: t("local-network.network.iface.row_range_ifaces"),
          value: hist ? t("local-network.network.iface.count", { count: hist.interfaces.length }) : "–",
        },
    ...(isLive
      ? []
      : [{ label: t("local-network.network.iface.row_retention"), value: String(hist?.retention_days ?? "–") }]),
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
        <Card data-testid="net-latency-card">
          <NetLatency data={data} />
        </Card>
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
