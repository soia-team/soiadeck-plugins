import type { StyleXStyles } from "@stylexjs/stylex";
import {
  Avatar,
  Button,
  EmptyState,
  Heading,
  HStack,
  Icon,
  IconButton,
  SdChevronLeft,
  SdDownload,
  SdList,
  SdPlus,
  SdTrash,
  Skeleton,
  StackItem,
  StatusDot,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import { useLocale } from "@soiadeck/i18n-ts";
import { usePluginMessages } from "../../i18n";
import { MODEL_STATE_DOT, MODEL_STATE_LABEL_KEY } from "../../lib/model-state-badge";
import type { Model } from "../../types/dto";
import { chatStyles } from "./chat.stylex";

const PRESET_PROMPT_KEYS = [
  "local-llm.chat.preset.intro",
  "local-llm.chat.preset.quicksort",
  "local-llm.chat.preset.kvcache",
] as const;

export interface ChatTopbarProps {
  model: Model | undefined;
  displayName: string;
  modelRunning: boolean;
  capsReady: boolean;
  capsPort: number | undefined;
  capsErr: string | null;
  hasCompletedTurns: boolean;
  userTurns: number;
  summaryUsage: string;
  busy: boolean;
  hasMessages: boolean;
  onBack: () => void;
  onOpenDrawer: () => void;
  onExport: () => void;
  onClear: () => void;
  onNewSession: () => void;
}

export function ChatTopbar({
  model,
  displayName,
  modelRunning,
  capsReady,
  capsPort,
  capsErr,
  hasCompletedTurns,
  userTurns,
  summaryUsage,
  busy,
  hasMessages,
  onBack,
  onOpenDrawer,
  onExport,
  onClear,
  onNewSession,
}: ChatTopbarProps) {
  const { t } = usePluginMessages();
  const { t: platformT } = useLocale();

  return (
    <HStack gap={2} vAlign="center" xstyle={chatStyles.topbar} data-testid="chat-topbar">
      <Button
        variant="quiet"
        size="sm"
        icon={<Icon icon={SdChevronLeft} size={14} />}
        onClick={onBack}
        data-testid="chat-back"
      >
        {platformT("platform.detail.back")}
      </Button>

      <IconButton
        size="ghost-ic"
        variant="ghost"
        icon={<Icon icon={SdList} size={16} />}
        label={t("local-llm.chat.action.sessions-drawer")}
        xstyle={chatStyles.narrowOnly}
        onClick={onOpenDrawer}
        data-testid="chat-sessions-toggle"
      />

      <HStack gap={1.5} vAlign="center" xstyle={chatStyles.modelChip}>
        <StatusDot
          variant={model ? MODEL_STATE_DOT[model.state] : "neutral"}
          label={model ? t(MODEL_STATE_LABEL_KEY[model.state]) : t("local-llm.chat.state.unknown")}
        />
        <Text type="supporting" weight="semibold" color="primary" xstyle={chatStyles.modelChipName} title={displayName}>
          {displayName}
        </Text>
        {capsPort != null && (
          <Text type="supporting" color="secondary" xstyle={chatStyles.mono}>
            :{capsPort}
          </Text>
        )}
      </HStack>

      <StackItem xstyle={chatStyles.hideNarrow}>
        {capsReady ? (
          <Text type="supporting" color={modelRunning ? "secondary" : "warning"}>
            {modelRunning ? t("local-llm.chat.meta.direct-live") : t("local-llm.chat.meta.not-running")}
          </Text>
        ) : capsErr ? null : (
          <Skeleton w={96} h={14} />
        )}
      </StackItem>

      <StackItem xstyle={chatStyles.grow} />

      <HStack gap={1} vAlign="center" flexNone>
        {hasCompletedTurns && (
          <Text type="supporting" color="secondary" xstyle={[chatStyles.hideMedium, chatStyles.num] as StyleXStyles}>
            {t("local-llm.chat.meta.turns-summary", { turns: userTurns, usage: summaryUsage })}
          </Text>
        )}
        <IconButton
          size="ghost-ic"
          variant="ghost"
          icon={<Icon icon={SdDownload} size={16} />}
          label={t("local-llm.chat.action.export")}
          tooltip={t("local-llm.chat.action.export")}
          onClick={onExport}
          disabled={busy || !hasMessages}
          data-testid="chat-export"
        />
        <IconButton
          size="ghost-ic"
          variant="ghost"
          icon={<Icon icon={SdTrash} size={16} />}
          label={t("local-llm.chat.action.clear")}
          tooltip={t("local-llm.chat.action.clear")}
          onClick={onClear}
          disabled={busy || !hasMessages}
          data-testid="chat-clear"
        />
        <Button
          size="sm"
          variant="secondary"
          icon={<Icon icon={SdPlus} size={14} />}
          onClick={onNewSession}
          disabled={busy}
          data-testid="chat-new-session"
        >
          {t("local-llm.chat.action.new-session")}
        </Button>
      </HStack>
    </HStack>
  );
}

export interface ChatEmptyStageProps {
  modelRunning: boolean;
  displayName: string;
  shortName: string;
  activePort: number | string;
  usage: string | null | undefined;
  busy: boolean;
  onSelectPrompt: (prompt: string) => void;
  onBack: () => void;
}

export function ChatEmptyStage({
  modelRunning,
  displayName,
  shortName,
  activePort,
  usage,
  busy,
  onSelectPrompt,
  onBack,
}: ChatEmptyStageProps) {
  const { t } = usePluginMessages();

  if (!modelRunning) {
    return (
      <StackItem xstyle={chatStyles.emptyStopped}>
        <EmptyState
          icon={<Icon name="host" size="lg" />}
          title={t("local-llm.chat.empty.title.not-running")}
          description={t("local-llm.chat.empty.not-running")}
          actions={
            <Button size="md" variant="primary" onClick={onBack} data-testid="chat-empty-back">
              {t("local-llm.chat.empty.action.back")}
            </Button>
          }
        />
      </StackItem>
    );
  }

  return (
    <VStack gap={2} hAlign="center" xstyle={chatStyles.emptyReady} data-testid="chat-empty-ready">
      <Avatar size={40} orb="default" name={displayName} />
      <Heading level={2}>{t("local-llm.chat.empty.prompt-title", { model: shortName })}</Heading>
      <Text type="body" color="secondary">
        {t("local-llm.chat.empty.prompt-subtitle", { port: activePort })}
      </Text>
      {usage && (
        <Text type="supporting" color="secondary">
          {t("local-llm.chat.empty.usage", { usage })}
        </Text>
      )}
      <HStack gap={2} wrap="wrap" xstyle={chatStyles.presets} data-testid="chat-presets">
        {PRESET_PROMPT_KEYS.map((key) => {
          const prompt = t(key);
          return (
            <Button
              key={key}
              size="sm"
              variant="secondary"
              disabled={busy}
              onClick={() => onSelectPrompt(prompt)}
              data-testid="chat-preset"
            >
              {prompt}
            </Button>
          );
        })}
      </HStack>
    </VStack>
  );
}
