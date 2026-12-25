import {
  Banner,
  Card,
  HStack,
  IconTile,
  PageHeader,
  SdGauge,
  SearchField,
  Skeleton,
  StackItem,
  StatusDot,
  Tabs,
  Text,
  type StatusDotVariant,
} from "@soiadeck/ui-system-ts";
import { llmTabsRow } from "../../components/llm-navigation";
import type { PluginT } from "../../i18n";
import type { MarketMachine } from "../../types/dto";
import { FIT_LABEL_KEY, FIT_TONE, type FitTone, isEstimatedMemoryMachine, isLowMemoryMachine } from "./model";
import { marketStyles as s } from "./market.stylex";

const TIER_DOT_VARIANT: Record<FitTone, StatusDotVariant> = {
  ok: "success",
  fine: "accent",
  tight: "warning",
  over: "error",
};

function MachineHardwareBar({ mach, t }: { mach: MarketMachine; t: PluginT }) {
  const tiers = mach.tiers ?? [];
  const estimated = isEstimatedMemoryMachine(mach);
  const capLabel = estimated
    ? mach.vram_human
      ? t("local-llm.market.mach.vram")
      : mach.available_human
        ? t("local-llm.market.mach.available")
        : t("local-llm.market.mach.estimate-cap")
    : t("local-llm.market.mach.gpu");
  const capValue = estimated ? (mach.vram_human ?? mach.available_human ?? mach.gpu_limit_human) : mach.gpu_limit_human;
  return (
    <Card variant="solid" radius="box" padded={false} xstyle={s.machCard} data-testid="market-machine-bar">
      <HStack gap={4} vAlign="center" wrap="wrap">
        <IconTile icon={SdGauge} variant="status" status="info" size="row" />
        {mach.mem_human && (
          <Text type="supporting" color="secondary">
            {t(estimated ? "local-llm.market.mach.memory-system" : "local-llm.market.mach.memory")}{" "}
            <Text as="span" type="supporting" weight="semibold" color="primary">
              {mach.mem_human}
            </Text>
          </Text>
        )}
        {capValue && (
          <Text type="supporting" color="secondary">
            {capLabel}{" "}
            <Text as="span" type="supporting" weight="semibold" color="primary">
              {capValue}
            </Text>
            {!estimated && mach.mem_human ? t("local-llm.market.mach.total-paren", { total: mach.mem_human }) : ""}
          </Text>
        )}
        {tiers.map((tier) => {
          const tone = FIT_TONE[tier.label];
          const label = FIT_LABEL_KEY[tier.label] ? t(FIT_LABEL_KEY[tier.label]) : tier.label;
          const text = tier.max_human
            ? t("local-llm.market.tier-hint.tier-max", { label, max: tier.max_human })
            : t("local-llm.market.tier-hint.tier-more", { label });
          return (
            <HStack key={tier.label} gap={1.5} vAlign="center">
              <StatusDot variant={tone ? TIER_DOT_VARIANT[tone] : "neutral"} size="compact" label={label} />
              <Text type="supporting" color="secondary">
                {text}
              </Text>
            </HStack>
          );
        })}
      </HStack>
    </Card>
  );
}

export function MarketHeader({
  headFacts,
  q,
  setQ,
  mach,
  machErr,
  pageTabs,
  t,
}: {
  headFacts: string[];
  q: string;
  setQ: (v: string) => void;
  mach: MarketMachine | null;
  machErr: string | null;
  pageTabs: ReturnType<typeof import("../../hooks/use-llm-navigation").useLlmPageTabs>;
  t: PluginT;
}) {
  const facts =
    headFacts.length > 0
      ? headFacts
      : machErr
        ? [t("local-llm.market.machine.load-failed")]
        : [<Skeleton key="loading" w={240} h={13} />];

  return (
    <>
      <PageHeader
        title={t("local-llm.market.page-title")}
        facts={facts}
        actions={
          <SearchField
            label={t("local-llm.market.search.label")}
            placeholder={t("local-llm.market.search.placeholder")}
            value={q}
            onChange={(value) => setQ(value)}
            xstyle={s.headSearch}
          />
        }
      />

      {pageTabs && (
        <StackItem xstyle={llmTabsRow} data-testid="llm-tabs">
          <Tabs {...pageTabs} />
        </StackItem>
      )}

      {mach && isLowMemoryMachine(mach) && (
        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.market.low-memory.notice")}
          description={t("local-llm.market.low-memory.description")}
          data-testid="market-low-memory-banner"
        />
      )}

      {mach && (mach.mem_human || mach.gpu_limit_human || (mach.tiers && mach.tiers.length > 0)) && (
        <MachineHardwareBar mach={mach} t={t} />
      )}

      {mach && mach.fit_supported === false && (
        <Banner tier="note" status="info" title={mach.fit_unsupported_note ?? t("local-llm.market.fit.unsupported")} />
      )}
      {machErr && (
        <Banner tier="note" status="warning" title={t("local-llm.market.machine.error", { error: machErr })} />
      )}
    </>
  );
}
