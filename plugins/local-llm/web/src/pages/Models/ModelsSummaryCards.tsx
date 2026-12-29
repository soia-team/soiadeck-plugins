import { Fragment, type ReactNode } from "react";
import {
  Badge,
  Card,
  CardHead,
  Grid,
  Heading,
  HStack,
  SdBeaker,
  SdGauge,
  SegmentBar,
  Text,
  VStack,
  formatBytes,
  type ChartTone,
  type SegmentBarSegment,
} from "@soiadeck/ui-system-ts";
import type { Machine } from "@soiadeck/client-sdk-ts/types";
import { usePluginMessages } from "../../i18n";
import type { Model, ModelsResponse } from "../../types/dto";
import { isStartTransitionActive, type ModelOpEntry } from "../../lib/model-lifecycle";
import { residentBytesOf } from "./ModelRowExtras";
import { modelsSummaryStyles as s } from "./models-summary.stylex";

const BYTES_PER_GIB = 1024 * 1024 * 1024;
const SEG_TONES: readonly ChartTone[] = ["cyan", "purple", "pink"];

interface ResidentSegment {
  readonly name: string;
  readonly bytes: number;
  readonly gb: number;
  readonly tone: ChartTone;
}

function collectResidentSegments(models: readonly Model[]): ResidentSegment[] {
  const seenPid = new Set<number>();
  const out: ResidentSegment[] = [];
  for (const m of models) {
    if (!m.running && m.state !== "running" && m.state !== "loading" && m.state !== "referenced") {
      continue;
    }
    const bytes = residentBytesOf(m);
    if (bytes == null || bytes <= 0) continue;
    const pid = m.runtime?.pid ?? m.running?.pid ?? null;
    if (pid != null) {
      if (seenPid.has(pid)) continue;
      seenPid.add(pid);
    }
    const tone = SEG_TONES[out.length % SEG_TONES.length];
    out.push({ name: m.name, bytes, gb: bytes / BYTES_PER_GIB, tone });
  }
  return out;
}

function formatTestTimestamp(ts: number, locale: string): string {
  return new Date(ts * 1000).toLocaleString(locale, {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

type ModelsResponseWithGpu = ModelsResponse & {
  gpu_limit_bytes?: number | null;
  gpu_limit_human?: string | null;
};

type LastTestWithExcerpt = NonNullable<ModelsResponse["last_test"]> & {
  reply_excerpt?: string | null;
};

function formatLimitGb(limitGb: number): number {
  const rounded = Number(limitGb.toFixed(1));
  return Number.isInteger(rounded) ? Math.round(rounded) : rounded;
}

export function ModelsSummaryCards({
  models,
  operations,
  response,
  machine,
}: {
  models: readonly Model[];
  operations?: Record<string, ModelOpEntry>;
  response: ModelsResponse | null | undefined;
  machine: Machine | null | undefined;
}) {
  const { t, locale } = usePluginMessages();
  const segs = collectResidentSegments(models);
  const totalBytes = segs.reduce((sum, item) => sum + item.bytes, 0);
  const totalGb = totalBytes / BYTES_PER_GIB;
  const loadingBytes = models.reduce((sum, item) => {
    if (item.running) return sum;
    const op = item.config && operations ? operations[item.config] : null;
    if (!isStartTransitionActive(op, item.state, item.active_operation)) return sum;
    return sum + (item.size_bytes > 0 ? item.size_bytes : 0);
  }, 0);
  const respGpuBytes = (response as ModelsResponseWithGpu | null | undefined)?.gpu_limit_bytes;
  const rawGpuLimitGb = typeof respGpuBytes === "number" && respGpuBytes > 0 ? respGpuBytes / BYTES_PER_GIB : null;
  const gpuLimitGb = rawGpuLimitGb ?? machine?.mem_total_gb ?? null;
  const gpuLimitBytes = gpuLimitGb != null ? gpuLimitGb * BYTES_PER_GIB : null;
  const loadingOverLimit = loadingBytes > 0 && gpuLimitBytes != null && totalBytes + loadingBytes > gpuLimitBytes;
  const pctUsed = gpuLimitGb && gpuLimitGb > 0 ? Math.min(100, Math.round((totalGb / gpuLimitGb) * 100)) : null;

  const barSegments: SegmentBarSegment[] = segs.map((item) => ({
    value: item.gb,
    label: item.name,
    tone: item.tone,
    hint: `${item.name} ${formatBytes(item.bytes, { locale, style: "binary" })}`,
    legendLabel: `${item.name} ${formatBytes(item.bytes, { locale, style: "binary" })}`,
  }));
  if (gpuLimitGb && gpuLimitGb > totalGb && segs.length > 0) {
    const freeGb = gpuLimitGb - totalGb;
    const freeText = formatBytes(freeGb * BYTES_PER_GIB, { locale, style: "binary" });
    barSegments.push({
      value: freeGb,
      label: t("local-llm.models.summary-card.memory.available"),
      tone: "track",
      hint: `${t("local-llm.models.summary-card.memory.available")} ${freeText}`,
      legendLabel: `${t("local-llm.models.summary-card.memory.available")} ${freeText}`,
    });
  }

  const lastTest = (response?.last_test ?? null) as LastTestWithExcerpt | null;
  const lastTestMeta: Array<{ key: string; node: ReactNode }> = [];
  if (lastTest) {
    if (lastTest.model) lastTestMeta.push({ key: "model", node: lastTest.model });
    if (lastTest.ttft_ms != null) {
      lastTestMeta.push({
        key: "ttft",
        node: t("local-llm.models.summary-card.last-test.ttft", { ms: lastTest.ttft_ms }),
      });
    }
    if (lastTest.latency_ms != null) {
      lastTestMeta.push({
        key: "latency",
        node: t("local-llm.models.summary-card.last-test.latency", { ms: lastTest.latency_ms }),
      });
    }
    if (lastTest.completion_tokens != null) {
      lastTestMeta.push({
        key: "tokens",
        node: t("local-llm.models.summary-card.last-test.tokens", { count: lastTest.completion_tokens }),
      });
    }
  }
  const memorySub =
    machine?.mem_total_gb != null
      ? t("local-llm.models.summary-card.memory.sub", {
          total: machine.mem_total_gb,
          limit: gpuLimitGb != null ? formatLimitGb(gpuLimitGb) : machine.mem_total_gb,
        })
      : undefined;

  return (
    <Grid xstyle={s.grid} data-testid="models-summary-cards">
      <Card variant="solid" radius="box" data-testid="models-memory-card">
        <CardHead
          density="flush"
          icon={SdGauge}
          title={t("local-llm.models.summary-card.memory.title")}
          sub={memorySub}
        />
        <VStack xstyle={s.cardBody}>
          <HStack xstyle={s.metricRow}>
            <Heading level={2} data-testid="models-memory-total">
              <Text as="span" type="inherit" hasTabularNumbers>
                {segs.length > 0 ? formatBytes(totalBytes, { locale, style: "binary" }) : "—"}
              </Text>
            </Heading>
            {segs.length > 0 && (
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {pctUsed != null
                  ? t("local-llm.models.summary-card.memory.pct", { pct: pctUsed })
                  : t("local-llm.models.summary-card.memory.resident")}
              </Text>
            )}
            {loadingOverLimit && (
              <Text type="supporting" color="warning" xstyle={s.metricWarn} data-testid="models-memory-loading-warning">
                {t("local-llm.models.summary-card.memory.loading-over", {
                  size: formatBytes(loadingBytes, { locale, style: "binary" }),
                })}
              </Text>
            )}
          </HStack>
          {segs.length > 0 ? (
            <SegmentBar
              size="md"
              ariaLabel={t("local-llm.models.summary-card.memory.title")}
              total={gpuLimitGb ?? undefined}
              segments={barSegments}
            />
          ) : (
            <Text type="supporting" color="secondary" xstyle={s.subLine}>
              {t("local-llm.models.summary-card.memory.empty")}
            </Text>
          )}
        </VStack>
      </Card>

      <Card variant="solid" radius="box" data-testid="models-last-test-card">
        <CardHead
          density="flush"
          icon={SdBeaker}
          title={t("local-llm.models.summary-card.last-test.title")}
          extra={
            lastTest ? (
              <Text type="supporting" color="secondary" hasTabularNumbers>
                {formatTestTimestamp(lastTest.ts, locale)}
              </Text>
            ) : undefined
          }
        />
        <VStack xstyle={s.cardBody}>
          <HStack xstyle={s.metricRow}>
            <Heading level={2} data-testid="models-last-test-tok">
              <Text as="span" type="inherit" hasTabularNumbers>
                {lastTest?.tok_s != null ? `${lastTest.tok_s.toFixed(1)} tok/s` : "—"}
              </Text>
            </Heading>
            {lastTest && (
              <Badge variant={lastTest.ok ? "green" : "red"} soft>
                {lastTest.ok
                  ? t("local-llm.models.summary-card.last-test.pass")
                  : t("local-llm.models.summary-card.last-test.fail")}
              </Badge>
            )}
          </HStack>
          {lastTest ? (
            <>
              <Text type="supporting" color="secondary" hasTabularNumbers textWrap="pretty" xstyle={s.subLine}>
                {lastTestMeta.map((part, index) => (
                  <Fragment key={part.key}>
                    {index > 0 && " · "}
                    {part.key === "model" ? (
                      <Text as="span" type="inherit" color="inherit">
                        {part.node}
                      </Text>
                    ) : (
                      <Text as="span" type="inherit" color="inherit" whiteSpace="nowrap">
                        {part.node}
                      </Text>
                    )}
                  </Fragment>
                ))}
              </Text>
              {lastTest.ok && lastTest.reply_excerpt && (
                <Text
                  type="supporting"
                  color="secondary"
                  textWrap="pretty"
                  xstyle={s.replyExcerpt}
                  data-testid="models-last-test-reply"
                >
                  {t("local-llm.models.summary-card.last-test.reply", { excerpt: lastTest.reply_excerpt })}
                </Text>
              )}
              {!lastTest.ok && lastTest.error && (
                <Text type="supporting" color="secondary" xstyle={s.subLine}>
                  {lastTest.error}
                </Text>
              )}
            </>
          ) : (
            <Text type="supporting" color="secondary" xstyle={s.subLine}>
              —
            </Text>
          )}
        </VStack>
      </Card>
    </Grid>
  );
}
