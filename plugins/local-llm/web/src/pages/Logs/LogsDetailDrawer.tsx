import {
  Button,
  HStack,
  Icon,
  ListDetail,
  LogAroundList,
  LogDetail,
  LogDetailSiblingNav,
  LogLevelPill,
  LogMessageText,
  SdFileLog,
  Text,
  VStack,
  type LogLevel,
} from "@soiadeck/ui-system-ts";
import {
  buildAroundLines,
  buildDetailAttributes,
  buildDetailCorrelations,
  buildDetailFields,
  buildDetailResources,
  sanitizeDisplayText,
  type ParsedLogEntry,
  type TFunction,
} from "./log-parser";
import { logsStyles as s } from "./logs.stylex";

export interface LogsDetailDrawerProps {
  entry: ParsedLogEntry;
  allEntries: readonly ParsedLogEntry[];
  fileName: string;
  model?: string;
  siblingIndex: number;
  sameLevelCount: number;
  aroundOpen: boolean;
  onToggleAround: () => void;
  onSelectSibling: (delta: -1 | 1) => void;
  onSelectEntry: (id: number) => void;
  onFilterPattern: (patternId: string) => void;
  onFilterToken: (value: string) => void;
  onFeedback: (msg: string) => void;
  onClose: () => void;
  t: TFunction;
}

const LEVEL_KEYS: Record<LogLevel, string> = {
  critical: "local-llm.logs.level.err",
  error: "local-llm.logs.level.err",
  warn: "local-llm.logs.level.warn",
  info: "local-llm.logs.level.info",
  debug: "local-llm.logs.level.debug",
};

function detailTone(level: LogLevel): "red" | "amber" | "cyan" {
  if (level === "critical" || level === "error") return "red";
  if (level === "warn") return "amber";
  return "cyan";
}

export function LogsDetailDrawer({
  entry,
  allEntries,
  fileName,
  model,
  siblingIndex,
  sameLevelCount,
  aroundOpen,
  onToggleAround,
  onSelectSibling,
  onSelectEntry,
  onFilterPattern,
  onFilterToken,
  onFeedback,
  onClose,
  t,
}: LogsDetailDrawerProps) {
  const levelWord = entry.levelWord ?? t(LEVEL_KEYS[entry.viewerLevel] as never);
  const around = aroundOpen ? buildAroundLines(allEntries, entry.id) : [];

  const handleCopyForAi = async () => {
    const contextLines = buildAroundLines(allEntries, entry.id)
      .map((line) => `${line.ts} [${line.level ?? "info"}] ${sanitizeDisplayText(line.text)}`)
      .join("\n");
    const markdown = [
      t("local-llm.logs.detail.ai-prompt-desc"),
      "",
      "```text",
      `[${levelWord}] ${entry.ts || "-"} (${entry.src})`,
      sanitizeDisplayText(entry.text),
      contextLines ? `\n--- context ---\n${contextLines}` : "",
      "```",
    ].join("\n");
    try {
      await navigator.clipboard.writeText(markdown);
      onFeedback(t("local-llm.logs.detail.copied-ai"));
    } catch {
      onFeedback(t("local-llm.logs.detail.copy-ai-failed"));
    }
  };

  const kicker = (
    <HStack xstyle={s.detailKicker} data-testid="logs-detail-kicker">
      <LogLevelPill level={entry.viewerLevel} label={levelWord} />
      <Text as="span" type="supporting" family="mono" hasTabularNumbers>
        {entry.ts || `#${entry.id + 1}`}
      </Text>
      <Text as="span" type="supporting" family="mono" color="secondary" xstyle={s.detailKickerSource}>
        {entry.src}
      </Text>
      {siblingIndex >= 0 ? (
        <LogDetailSiblingNav
          index={siblingIndex}
          total={sameLevelCount}
          levelLabel={levelWord}
          onPrev={() => onSelectSibling(-1)}
          onNext={() => onSelectSibling(1)}
          data-testid="logs-detail-siblings"
        />
      ) : null}
    </HStack>
  );

  return (
    <ListDetail
      icon={<SdFileLog aria-hidden="true" />}
      tone={detailTone(entry.viewerLevel)}
      kicker={kicker}
      closeLabel={t("local-llm.logs.detail.close")}
      onClose={onClose}
      data-testid="logs-detail"
    >
      <VStack xstyle={s.detailBody} data-testid="logs-detail-body">
        <HStack xstyle={s.detailActions} data-testid="logs-detail-actions">
          <Button
            size="sm"
            variant="secondary"
            aria-pressed={aroundOpen}
            pressed={aroundOpen}
            leading={<Icon name="list" size={14} aria-hidden="true" />}
            onClick={onToggleAround}
            data-testid="logs-detail-around"
          >
            {t("local-llm.logs.detail.around")}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            leading={<Icon name="sparkles" size={14} aria-hidden="true" />}
            onClick={() => void handleCopyForAi()}
            data-testid="logs-detail-copy-ai"
          >
            {t("local-llm.logs.detail.copy-ai")}
          </Button>
          <Button
            size="sm"
            variant="secondary"
            leading={<Icon name="search" size={14} aria-hidden="true" />}
            onClick={() => onFilterPattern(entry.patternId)}
            data-testid="logs-detail-similar"
          >
            {t("local-llm.logs.detail.similar")}
          </Button>
        </HStack>

        {aroundOpen ? (
          <LogAroundList
            lines={around}
            currentId={entry.id}
            onSelect={(line) => onSelectEntry(Number(line.id))}
            title={t("local-llm.logs.detail.around-title")}
            data-testid="logs-detail-around-list"
          />
        ) : (
          <LogDetail
            message={<LogMessageText text={entry.text} terms={[]} statusColors />}
            fields={buildDetailFields(entry, fileName)}
            attributes={buildDetailAttributes(entry)}
            correlations={buildDetailCorrelations(entry, onFilterToken)}
            resources={buildDetailResources(model, fileName)}
            data-testid="logs-detail-content"
          />
        )}
      </VStack>
    </ListDetail>
  );
}
