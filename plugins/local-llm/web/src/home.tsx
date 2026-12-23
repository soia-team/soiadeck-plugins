import type {
  PluginHomeCardProps,
  PluginHomeContribution,
  PluginHomeHost,
  PluginHomeSummary,
  PluginPlatformSlotSnapshot,
} from "@soiadeck/plugin-api-ts";
import type { Locale } from "@soiadeck/i18n-ts";
import type { Machine } from "@soiadeck/client-sdk-ts/types";
import {
  Card,
  HStack,
  List,
  ListItem,
  MetadataList,
  MetadataListItem,
  Skeleton,
  StatusDot,
  Text,
  VStack,
  formatBytes,
  type StatusDotVariant,
} from "@soiadeck/ui-system-ts";
import { MemoryBar } from "./home/MemoryBar";
import { useModelsSlot } from "./state/store";
import type { Model } from "./types/dto";

type Translate = PluginHomeHost["t"];

interface HistoryLastTest {
  readonly last_test?: { readonly tok_s?: number | null } | null;
}

const machineOf = (slot: PluginPlatformSlotSnapshot): Machine | null => (slot.data as Machine | null) ?? null;
const lastTestOf = (slot: PluginPlatformSlotSnapshot) => (slot.data as HistoryLastTest | null)?.last_test ?? null;

const dotOf = (m: Model): StatusDotVariant => (m.running ? "success" : m.state === "referenced" ? "accent" : "neutral");

function descOf(m: Model, t: Translate) {
  const rt = m.running;
  if (!rt) return m.engines_supported?.length ? m.engines_supported.join(" / ") : undefined;
  const bits = [rt.engine, rt.role === "draft" ? t("platform.deck.draft-model") : null].filter(Boolean);
  return bits.join(" · ") || undefined;
}

function useSummary(host: PluginHomeHost): PluginHomeSummary {
  const { t } = host;
  const models = useModelsSlot();
  const ms = models.data?.models ?? [];
  const running = ms.filter((x) => x.running);
  const unavailable = Boolean(models.error && !models.data);
  return {
    loading: models.loading,
    unavailable,
    headline: running.length
      ? t("platform.deck.count-models-running", { value_0: running.length })
      : t("platform.deck.no-models-running"),
    note: ms.length && !running.length ? { text: t("platform.deck.no-models-started") } : null,
    lead: null,
    error:
      models.error && !ms.length
        ? { testId: "deck-models-error", title: t("platform.deck.model-list-unavailable"), description: models.error }
        : null,
  };
}

function ModelsHomeCard({ host }: PluginHomeCardProps) {
  const { t } = host;
  const locale = host.locale as Locale;
  const stateLabel: Record<Model["state"], string> = {
    downloading: t("platform.deck.downloading"),
    loading: t("platform.deck.loading"),
    referenced: t("platform.deck.referenced"),
    running: t("platform.home-v2.host.connected"),
    stopped: t("platform.deck.stopped"),
    unknown: t("platform.deck.unknown-state"),
  };
  const models = useModelsSlot();
  const m = machineOf(host.machine);
  const ms = models.data?.models ?? [];
  const running = ms.filter((x) => x.running);
  const modelsUnavailable = Boolean(models.error && !models.data);
  const lastTest = lastTestOf(host.history);

  const ordered = [...ms].sort(
    (a, b) => (b.running ? 1 : 0) - (a.running ? 1 : 0) || (b.size_bytes || 0) - (a.size_bytes || 0),
  );

  return (
    <Card
      title={t("platform.detail.model.module")}
      icon="list"
      extra={t("platform.deck.all")}
      onClick={() => host.navigate("llm")}
    >
      <VStack gap={3}>
        <HStack gap={2} vAlign="end">
          {models.loading ? (
            <Skeleton w={64} h={38} />
          ) : modelsUnavailable ? (
            <>
              <Text type="display-3">—</Text>
              <Text type="supporting" color="secondary">
                {t("platform.deck.model-data-pending")}
              </Text>
            </>
          ) : (
            <>
              <Text type="display-3" hasTabularNumbers>
                {running.length}
              </Text>
              <Text type="supporting" color="secondary">
                {t("platform.deck.running")}
                {ms.length}
                {t("platform.deck.models-total")}
              </Text>
            </>
          )}
        </HStack>

        <List tier="rows">
          {models.loading
            ? [0, 1, 2, 3].map((i) => (
                <ListItem
                  key={i}
                  label=""
                  startContent={<Skeleton w={7} h={7} r={4} />}
                  description={<Skeleton w={170} h={13} />}
                  endContent={<Skeleton w={80} h={11} />}
                />
              ))
            : ordered.slice(0, 5).map((x) => (
                <ListItem
                  key={x.name}
                  startContent={<StatusDot variant={dotOf(x)} label={stateLabel[x.state]} />}
                  label={x.name}
                  description={descOf(x, t)}
                  endContent={
                    <Text type="supporting" color="secondary" hasTabularNumbers>
                      {`${x.size || "—"} · ${x.running ? (x.port ? ":" + x.port : t("platform.home-v2.host.connected")) : stateLabel[x.state]}`}
                    </Text>
                  }
                />
              ))}
        </List>

        <MemoryBar machine={m} running={running} allModels={ms} t={t} />

        <MetadataList tier="grid">
          <MetadataListItem label={t("platform.deck.resident-memory")}>
            {formatBytes(m?.mem_used_gb == null ? null : m.mem_used_gb * 1024 ** 3, {
              locale,
              style: "compact",
              empty: "–",
            })}
          </MetadataListItem>
          <MetadataListItem label={t("platform.deck.running-2")}>
            {modelsUnavailable ? "— / —" : `${running.length} / ${ms.length}`}
          </MetadataListItem>
          <MetadataListItem label={t("platform.deck.ports-in-use")}>
            {[...new Set(running.map((x) => x.port).filter(Boolean))].join(" · ") || "–"}
          </MetadataListItem>
          <MetadataListItem label={t("platform.deck.latest-benchmark")}>
            {lastTest?.tok_s != null ? (
              <HStack gap={1} vAlign="end">
                <Text hasTabularNumbers>{lastTest.tok_s.toFixed(1)}</Text>
                <Text type="supporting" color="secondary">
                  tok/s
                </Text>
              </HStack>
            ) : (
              "–"
            )}
          </MetadataListItem>
        </MetadataList>
      </VStack>
    </Card>
  );
}

export const homeContribution: PluginHomeContribution = {
  order: 10,
  useSummary,
  Card: ModelsHomeCard,
};
