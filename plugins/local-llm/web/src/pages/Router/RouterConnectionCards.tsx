import { useState } from "react";
import {
  Badge,
  Card,
  Code,
  CopyValue,
  Grid,
  HStack,
  SegmentedControl,
  SegmentedControlItem,
  StackItem,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import type { CopyLabels } from "@soiadeck/ui-system-ts";
import type { RouterInfo } from "@soiadeck/client-sdk-ts/types";
import { usePluginMessages } from "../../i18n";
import { routerStyles as s } from "./router.stylex";

type EffortTier = "off" | "low" | "medium" | "high";

interface EffortTranslation {
  readonly templateKwargs: string;
  readonly reasoningEffort: string | null;
}

const EFFORT_TRANSLATIONS: Record<EffortTier, EffortTranslation> = {
  off: { templateKwargs: "enable_thinking=false", reasoningEffort: null },
  low: { templateKwargs: "enable_thinking=true", reasoningEffort: "reasoning_effort=low" },
  medium: { templateKwargs: "enable_thinking=true", reasoningEffort: "reasoning_effort=medium" },
  high: { templateKwargs: "enable_thinking=true", reasoningEffort: "reasoning_effort=high" },
};

export interface RouterConnectionCardsProps {
  readonly endpoint: RouterInfo["endpoint"];
  readonly copyLabels: CopyLabels;
  readonly onCopyFailed: (value: string) => void;
}

function ConnectionDetailsCard({ endpoint, copyLabels, onCopyFailed }: RouterConnectionCardsProps) {
  const { t } = usePluginMessages();
  const copyRows: ReadonlyArray<{
    readonly id: string;
    readonly label: string;
    readonly desc: string;
    readonly value: string;
    readonly testId: string;
  }> = [
    {
      id: "base-url",
      label: "baseURL",
      desc: t("local-llm.router.conn.base-url.desc"),
      value: endpoint.base_url,
      testId: "router-copy-base-url",
    },
    {
      id: "models",
      label: t("local-llm.gateway.endpoint.models"),
      desc: t("local-llm.router.conn.models.desc"),
      value: endpoint.curl,
      testId: "router-copy-models-curl",
    },
    {
      id: "health",
      label: t("local-llm.gateway.endpoint.health"),
      desc: t("local-llm.router.conn.health.desc"),
      value: endpoint.health_curl,
      testId: "router-copy-health-curl",
    },
  ];

  return (
    <Card
      variant="solid"
      padding={0}
      xstyle={s.card}
      contentXstyle={s.cardContent}
      data-testid="router-connection-card"
    >
      <HStack gap={2.5} vAlign="center" wrap="wrap" xstyle={s.cardHead}>
        <Text as="span" type="label" weight="bold">
          {t("local-llm.router.conn.title")}
        </Text>
        <StackItem xstyle={s.pushEnd}>
          <Badge tier="chip" variant="cyan">
            {t("local-llm.gateway.card.connection.extra")}
          </Badge>
        </StackItem>
      </HStack>

      <VStack gap={0} minWidthZero>
        {copyRows.map((row) => (
          <VStack key={row.id} gap={0} divider="top" xstyle={s.connRow}>
            <Grid xstyle={s.connRowGrid}>
              <VStack gap={0} xstyle={s.connLabel}>
                <Text as="span" type="supporting" weight="bold">
                  {row.label}
                </Text>
                <Text as="span" type="supporting" color="secondary">
                  {row.desc}
                </Text>
              </VStack>
              <Text as="span" minWidthZero title={row.value} xstyle={s.connCodeWrap}>
                <Code radius="gs" xstyle={s.connCode}>
                  {row.value}
                </Code>
              </Text>
              <CopyValue
                appearance="inline"
                value={row.value}
                labels={copyLabels}
                onCopyFailed={onCopyFailed}
                data-testid={row.testId}
              />
            </Grid>
          </VStack>
        ))}

        <VStack gap={0} divider="top" xstyle={s.connRow}>
          <Grid xstyle={s.connRowGrid}>
            <VStack gap={0} xstyle={s.connLabel}>
              <Text as="span" type="supporting" weight="bold">
                {t("local-llm.router.conn.token")}
              </Text>
              <Text as="span" type="supporting" color="secondary" title={endpoint.api_key_note}>
                {t("local-llm.router.conn.token.desc")}
              </Text>
            </VStack>
            <Text as="span" minWidthZero title={endpoint.token_file} xstyle={s.connCodeWrap}>
              <Code radius="gs" xstyle={s.connCode}>
                {endpoint.token_file}
              </Code>
            </Text>
            <HStack gap={1.5} vAlign="center" flexNone>
              <Badge tier="chip" variant="green">
                0600
              </Badge>
              <CopyValue
                appearance="inline"
                value={endpoint.token_file}
                labels={copyLabels}
                onCopyFailed={onCopyFailed}
                data-testid="router-copy-token-file"
              />
            </HStack>
          </Grid>
        </VStack>
      </VStack>
    </Card>
  );
}

function ThinkingDepthCard({ effortLevels }: { readonly effortLevels: readonly string[] }) {
  const { t } = usePluginMessages();
  const [tier, setTier] = useState<EffortTier>("medium");
  const mapped = EFFORT_TRANSLATIONS[tier];

  return (
    <Card variant="solid" padding={0} xstyle={s.card} contentXstyle={s.cardContent} data-testid="router-effort-card">
      <HStack gap={2.5} vAlign="center" wrap="wrap" xstyle={s.cardHead}>
        <Text as="span" type="label" weight="bold">
          {t("local-llm.router.effort.title")}
        </Text>
        <Text as="span" type="supporting" color="secondary">
          {t("local-llm.router.effort.subtitle")}
        </Text>
      </HStack>

      <SegmentedControl
        variant="dense"
        size="sm"
        label={t("local-llm.router.effort.title")}
        value={tier}
        onChange={(value) => setTier(value as EffortTier)}
        xstyle={s.effortTabs}
        data-testid="router-effort-tabs"
      >
        <SegmentedControlItem value="off" label={t("local-llm.router.effort.off")} />
        <SegmentedControlItem value="low" label={t("local-llm.router.effort.low")} />
        <SegmentedControlItem value="medium" label={t("local-llm.router.effort.medium")} />
        <SegmentedControlItem value="high" label={t("local-llm.router.effort.high")} />
      </SegmentedControl>

      <VStack gap={1.5} minWidthZero data-testid="router-effort-map">
        <HStack surface="note" justify="between" vAlign="center" wrap="wrap" gap={2} xstyle={s.effortMapRow}>
          <Text as="span" type="supporting" color="secondary">
            {t("local-llm.router.effort.map.template")}
          </Text>
          <Text
            as="span"
            type="supporting"
            family="mono"
            color="accent"
            xstyle={s.effortValue}
            data-testid="router-effort-template-value"
          >
            {mapped.templateKwargs}
          </Text>
        </HStack>

        <HStack surface="note" justify="between" vAlign="center" wrap="wrap" gap={2} xstyle={s.effortMapRow}>
          <Text as="span" type="supporting" color="secondary">
            {t("local-llm.router.effort.map.param")}
          </Text>
          <Text
            as="span"
            type="supporting"
            family="mono"
            color={mapped.reasoningEffort ? "accent" : "secondary"}
            xstyle={s.effortValue}
            data-testid="router-effort-param-value"
          >
            {mapped.reasoningEffort ?? t("local-llm.router.effort.map.omitted")}
          </Text>
        </HStack>
      </VStack>

      {effortLevels.length > 0 && (
        <HStack gap={1.5} vAlign="center" wrap="wrap" data-testid="router-effort-levels">
          <Text as="span" type="supporting" color="secondary">
            {t("local-llm.router.effort.supported")}
          </Text>
          {effortLevels.map((level) => (
            <Code key={level} radius="chip">
              {level}
            </Code>
          ))}
        </HStack>
      )}

      <Text as="p" type="supporting" color="secondary" leading="hint" xstyle={s.cardHint}>
        {t("local-llm.router.effort.note")}
      </Text>
    </Card>
  );
}

export function RouterConnectionCards({ endpoint, copyLabels, onCopyFailed }: RouterConnectionCardsProps) {
  return (
    <Grid xstyle={s.bottomGrid} data-testid="router-connection-grid">
      <ConnectionDetailsCard endpoint={endpoint} copyLabels={copyLabels} onCopyFailed={onCopyFailed} />
      <ThinkingDepthCard effortLevels={endpoint.effort_levels} />
    </Grid>
  );
}
