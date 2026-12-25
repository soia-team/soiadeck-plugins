import type { ReactNode } from "react";
import {
  AreaChart,
  Card,
  CardHead,
  FilterChip,
  HStack,
  SdChart,
  Skeleton,
  Stack,
  Text,
  formatBytes,
  formatDuration,
} from "@soiadeck/ui-system-ts";
import type { Locale } from "@soiadeck/i18n-ts";
import type { PluginT } from "../../i18n";
import { RANGES, fmtGb, fmtPct, fmtTokValue } from "./model-detail-format";
import { modelDetailStyles as s } from "./model-detail.stylex";
import type { ModelHistoryData } from "./types";

interface ChartSeries {
  label: string;
  color: string;
  values: number[];
}

export function ModelDetailChartsCard({
  rangeLabel,
  hours,
  setHours,
  histNotice,
  histData,
  errorBanner,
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
  locale,
  t,
}: {
  rangeLabel: string;
  hours: number;
  setHours: (h: number) => void;
  histNotice: string | null;
  histData: ModelHistoryData | null;
  errorBanner: ReactNode;
  memSeries: ChartSeries[];
  memTicks: string[];
  pointTimes: string[];
  tokSeries: ChartSeries[];
  tokTicks: string[];
  tokTimes: string[];
  gpuSeries: ChartSeries[];
  gpuTicks: string[];
  gpuTimes: string[];
  peakRss: number | null;
  avgRss: number | null;
  locale: Locale;
  t: PluginT;
}) {
  const fmtMem = (mb: number | null | undefined) => formatBytes(mb == null ? null : mb * 1024 * 1024, { locale });

  return (
    <Card data-testid="model-detail-charts-card">
      <CardHead
        icon={SdChart}
        title={t("local-llm.model-detail.chart.title", { range: rangeLabel })}
        sub={
          histNotice
            ? t("local-llm.model-detail.history.unavailable")
            : histData
              ? typeof histData.bucket_seconds === "number" &&
                Number.isFinite(histData.bucket_seconds) &&
                histData.bucket_seconds > 0
                ? t("local-llm.model-detail.chart.bucket", {
                    seconds: histData.bucket_seconds,
                    count: histData.points.length,
                  })
                : t("local-llm.model-detail.chart.points-only", {
                    count: histData.points.length,
                  })
              : undefined
        }
        wrapActions
        actions={
          <HStack gap={1.5} wrap="wrap" data-testid="model-detail-chart-ranges">
            {RANGES.map(([key, h]) => (
              <FilterChip
                key={h}
                variant="page"
                selected={hours === h}
                onClick={() => setHours(h)}
                data-testid={`model-detail-range-${h}`}
              >
                {t(key)}
              </FilterChip>
            ))}
          </HStack>
        }
      />
      {errorBanner ? (
        errorBanner
      ) : histData ? (
        <>
          <Stack xstyle={s.curvesGrid} data-testid="model-detail-triple-charts">
            <Stack xstyle={s.curvePane} data-testid="model-detail-chart-memory">
              <Text as="span" type="supporting" color="secondary">
                {t("local-llm.detail.chart.mem-series")}
              </Text>
              <AreaChart
                height={150}
                yAxis={false}
                legendStyle="board"
                series={memSeries}
                fmt={fmtGb}
                labels={memTicks}
                times={pointTimes}
                ariaLabel={t("local-llm.model-detail.chart.mem-aria")}
              />
            </Stack>
            <Stack xstyle={s.curvePane} data-testid="model-detail-chart-tok">
              <Text as="span" type="supporting" color="secondary">
                {t("local-llm.detail.chart.tok-series")}
              </Text>
              <AreaChart
                height={150}
                yAxis={false}
                legendStyle="board"
                series={tokSeries}
                fmt={fmtTokValue}
                labels={tokTicks}
                times={tokTimes}
                ariaLabel={t("local-llm.detail.chart.tok-aria")}
              />
            </Stack>
            <Stack xstyle={s.curvePane} data-testid="model-detail-chart-gpu">
              <Text as="span" type="supporting" color="secondary">
                {t("local-llm.detail.chart.gpu-series")}
              </Text>
              <AreaChart
                height={150}
                yAxis={false}
                legendStyle="board"
                series={gpuSeries}
                fmt={fmtPct}
                labels={gpuTicks}
                times={gpuTimes}
                ariaLabel={t("local-llm.detail.chart.gpu-aria")}
              />
            </Stack>
          </Stack>
          <HStack wrap="wrap" xstyle={s.chartFoot}>
            <Text as="span" type="supporting" color="secondary">
              {t("local-llm.model-detail.chart.peak")}{" "}
              <Text as="span" type="supporting" weight="semibold" color="primary" hasTabularNumbers>
                {fmtMem(peakRss)}
              </Text>
            </Text>
            <Text as="span" type="supporting" color="secondary">
              {t("local-llm.model-detail.chart.avg")}{" "}
              <Text as="span" type="supporting" weight="semibold" color="primary" hasTabularNumbers>
                {fmtMem(avgRss)}
              </Text>
            </Text>
            <Text as="span" type="supporting" color="secondary">
              {t("local-llm.model-detail.chart.samples")}{" "}
              <Text as="span" type="supporting" weight="semibold" color="primary" hasTabularNumbers>
                {histData.points.reduce((n, p) => n + p.n, 0)}
              </Text>
            </Text>
            {histData.window_runtime_s != null && (
              <Text as="span" type="supporting" color="secondary">
                {t("local-llm.model-detail.chart.window-runtime")}{" "}
                <Text as="span" type="supporting" weight="semibold" color="primary" hasTabularNumbers>
                  {formatDuration(histData.window_runtime_s, { locale })}
                </Text>
              </Text>
            )}
          </HStack>
        </>
      ) : (
        <Skeleton w="100%" h={180} r={10} />
      )}
    </Card>
  );
}
