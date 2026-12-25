import {
  Button,
  Card,
  EmptyState,
  HStack,
  LogLevelPill,
  StatGrid,
  StatTile,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import { pct, type LogKpiItem, type LogPatternStat, type TFunction } from "./log-parser";
import { logsStyles as s } from "./logs.stylex";

export interface LogsStatsViewProps {
  kpis: readonly LogKpiItem[];
  patterns: readonly LogPatternStat[];
  totalVisible: number;
  onSelectPattern: (patternId: string) => void;
  t: TFunction;
}

export function LogsStatsView({ kpis, patterns, totalVisible, onSelectPattern, t }: LogsStatsViewProps) {
  return (
    <VStack xstyle={s.statsRoot} data-testid="logs-stats-view">
      <StatGrid columns={5} foldTo={2} data-testid="logs-kpi-grid">
        {kpis.map((item) => (
          <StatTile
            key={item.id}
            label={t(item.labelKey)}
            value={item.value}
            tone={item.tone === "bad" ? "error" : item.tone === "warn" ? "warning" : "neutral"}
            data-testid={`logs-kpi-${item.id}`}
          />
        ))}
      </StatGrid>

      <Card icon="list" title={t("local-llm.logs.patterns.title")} padding={0} data-testid="logs-patterns-card">
        {patterns.length === 0 ? (
          <EmptyState
            title={t("local-llm.logs.patterns.empty-title")}
            description={t("local-llm.logs.patterns.empty-desc")}
          />
        ) : (
          <VStack xstyle={s.patternList} gap={0}>
            <HStack xstyle={s.patternHeader}>
              <Text type="supporting" color="secondary">
                {t("local-llm.logs.patterns.col-template")}
              </Text>
              <Text type="supporting" color="secondary">
                {t("local-llm.logs.patterns.col-count")}
              </Text>
              <Text type="supporting" color="secondary">
                {t("local-llm.logs.patterns.col-last")}
              </Text>
            </HStack>
            {patterns.map((item) => (
              <Button
                key={item.id}
                variant="ghost"
                xstyle={s.patternRow}
                onClick={() => onSelectPattern(item.id)}
                data-testid={`logs-pattern-row-${item.id}`}
              >
                <HStack xstyle={s.patternRowInner}>
                  <LogLevelPill level={item.level} />
                  <Text as="span" family="mono" xstyle={s.patternTemplate} title={item.template}>
                    {item.template}
                  </Text>
                  <HStack xstyle={s.patternMeta}>
                    <Text as="span" type="supporting" family="mono" weight="medium">
                      {item.count.toLocaleString()} ({pct(item.count, totalVisible)})
                    </Text>
                    <Text as="span" type="supporting" family="mono" color="secondary">
                      {item.lastTs}
                    </Text>
                  </HStack>
                </HStack>
              </Button>
            ))}
          </VStack>
        )}
      </Card>
    </VStack>
  );
}
