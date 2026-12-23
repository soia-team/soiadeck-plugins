import { AreaChart, EmptyState, HStack, Icon, Skeleton, StatusWord, Text } from "@soiadeck/ui-system-ts";
import { colorVars } from "@soiadeck/ui-system-ts/tokens.stylex";
import { usePluginMessages } from "../../i18n";
import { clock, jitterVerdict, pickTicks } from "./net-format";
import type { NetworkData } from "./use-network-data";

const VERDICT_TONE = { ok: "ok", warn: "warn", bad: "danger", na: "neutral" } as const;

export function NetLatency({ data }: { data: NetworkData }) {
  const { t } = usePluginMessages();
  const { n, isLive, hist, loadingHist } = data;
  if (isLive) {
    return (
      <Text as="div" type="supporting" color="secondary">
        {t("local-network.network.latency.live_empty", { value: n?.latency_ms == null ? "–" : `${n.latency_ms} ms` })}
      </Text>
    );
  }
  if (loadingHist) return <Skeleton w="100%" h={150} r={10} />;
  const latPoints = hist?.latency_points ?? [];
  if (!latPoints.length) {
    return (
      <EmptyState
        isCompact
        icon={<Icon name="chart" size="lg" />}
        title={t("local-network.network.latency.empty")}
        data-testid="net-latency-empty"
      />
    );
  }
  const verdict = hist ? jitterVerdict(hist, t) : null;
  return (
    <>
      <AreaChart
        height={150}
        series={[
          {
            label: t("local-network.network.latency.series"),
            color: colorVars["--color-icon-purple"],
            values: latPoints.map((p) => p.ms_avg),
          },
        ]}
        fmt={(v) => `${Math.round(v)} ms`}
        labels={pickTicks(latPoints, (p) => clock(p.ts))}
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
          title={t("local-network.network.latency.jitter_title", {
            avg: hist?.latency_avg_ms ?? "–",
            samples: hist?.latency_samples ?? 0,
          })}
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
