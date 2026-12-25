import type { StyleXStyles } from "@stylexjs/stylex";
import { useMemo, useState } from "react";
import {
  Avatar,
  Badge,
  Banner,
  Button,
  CodeBlock,
  HStack,
  Icon,
  IconButton,
  Markdown,
  MenuGroupHeader,
  OptionMenu,
  SdArrowUp,
  SdCheck,
  SdCopy,
  SdRefresh,
  SdStop,
  StackItem,
  StatusDot,
  Text,
  TextArea,
  VStack,
  useClipboard,
} from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { formatMessageTime, rateUnit, type Msg } from "./chat-format";
import { chatStyles } from "./chat.stylex";

function Think({ text, ms, open, onToggle }: { text: string; ms?: number; open: boolean; onToggle: () => void }) {
  const { t } = usePluginMessages();
  const flat = text.replace(/\s+/g, " ").trim();
  return (
    <StackItem xstyle={chatStyles.think} data-testid="chat-think">
      <Button
        variant="text"
        size="sm"
        width="100%"
        xstyle={chatStyles.thinkToggle}
        onClick={onToggle}
        title={open ? t("local-llm.chat.think.collapse") : t("local-llm.chat.think.expand")}
        data-testid="chat-think-toggle"
      >
        <HStack gap={1.5} vAlign="center" xstyle={chatStyles.thinkRow}>
          <Text type="supporting" color="inherit" weight="bold" xstyle={chatStyles.thinkKind}>
            {t("local-llm.chat.think.title")}
          </Text>
          {ms != null && (
            <Text type="supporting" color="inherit" weight="medium" xstyle={chatStyles.mono}>
              · {(ms / 1000).toFixed(1)}s
            </Text>
          )}
          <Text type="supporting" color="inherit" weight="medium" xstyle={chatStyles.mono}>
            · {t("local-llm.chat.think.chars", { count: text.length })}
          </Text>
          <Text type="supporting" color="inherit" weight="semibold" xstyle={chatStyles.thinkCaret}>
            {open ? t("local-llm.chat.think.collapse-label") : t("local-llm.chat.think.expand-label")}
          </Text>
        </HStack>
      </Button>
      <Text
        as="div"
        type="supporting"
        color="secondary"
        xstyle={[chatStyles.thinkBody, open ? chatStyles.thinkBodyOpen : chatStyles.thinkBodyClamped] as StyleXStyles}
        data-testid="chat-think-body"
      >
        {open ? text : flat}
      </Text>
    </StackItem>
  );
}

function Stats({ s }: { s: NonNullable<Msg["stats"]> }) {
  const { t, locale } = usePluginMessages();
  const secs = s.ms / 1000;
  const real = s.outTok != null && s.outTok > 0;
  const rate = secs > 0 ? (real ? s.outTok! / secs : s.tokens > 1 ? s.tokens / secs : null) : null;
  const parts = [
    rate != null ? `${Math.round(rate)} ${rateUnit(t, real)}` : s.ms >= 1000 ? `${secs.toFixed(1)} s` : `${s.ms} ms`,
    s.ttft != null ? t("local-llm.chat.stats.ttft", { ms: s.ttft }) : null,
    real && s.inTok != null
      ? t("local-llm.chat.stats.in-out", {
          input: s.inTok.toLocaleString(locale),
          output: s.outTok!.toLocaleString(locale),
        })
      : real
        ? t("local-llm.chat.stats.total", { count: s.outTok!.toLocaleString(locale) })
        : null,
  ].filter(Boolean);
  return (
    <Text
      as="div"
      type="supporting"
      color="secondary"
      xstyle={[chatStyles.mono, chatStyles.num] as StyleXStyles}
      title={real ? t("local-llm.chat.stats.real-usage-title") : t("local-llm.chat.stats.chunk-usage-title")}
      data-testid="chat-msg-stats"
    >
      {parts.join(" · ")}
    </Text>
  );
}

export function Bubble({
  m,
  modelLabel,
  isLast,
  streaming,
  busy,
  onRegenerate,
}: {
  m: Msg;
  modelLabel: string;
  isLast: boolean;
  streaming: boolean;
  busy: boolean;
  onRegenerate: () => void;
}) {
  const { t } = usePluginMessages();
  const [openThink, setOpenThink] = useState(false);
  const { copy, isCopied } = useClipboard({ announce: t("local-llm.chat.action.copied-message") });

  const markdownComponents = useMemo(
    () => ({
      code: ({ code, language }: { code: string; language?: string }) => (
        <CodeBlock code={code} language={language} hasLanguageLabel hasCopyButton isWrapped width="100%" />
      ),
    }),
    [],
  );

  if (m.role === "user") {
    const timeLabel = formatMessageTime(m.createdAt);
    return (
      <VStack gap={1.5} xstyle={chatStyles.userTurn} data-testid="chat-bubble">
        <Text as="div" type="supporting" color="secondary" xstyle={chatStyles.userMeta}>
          {timeLabel
            ? `${t("local-llm.chat.bubble.user-label")} · ${timeLabel}`
            : t("local-llm.chat.bubble.user-label")}
        </Text>
        <StackItem xstyle={chatStyles.bubbleUser}>
          <Text as="div" type="body" color="primary" whiteSpace="pre-wrap">
            {m.text}
          </Text>
        </StackItem>
      </VStack>
    );
  }

  return (
    <VStack gap={2} xstyle={chatStyles.assistantTurn} data-testid="chat-bubble">
      <HStack gap={2} vAlign="center">
        <Avatar size={24} orb="default" name={modelLabel} />
        <Text type="supporting" weight="semibold" color="primary">
          {modelLabel}
        </Text>
        {streaming && (
          <HStack gap={1} vAlign="center">
            <StatusDot variant="accent" label={t("local-llm.chat.bubble.generating")} />
            <Text type="supporting" color="accent">
              {t("local-llm.chat.bubble.generating")}
            </Text>
          </HStack>
        )}
      </HStack>

      {m.think && <Think text={m.think} ms={m.thinkMs} open={openThink} onToggle={() => setOpenThink((v) => !v)} />}

      <VStack gap={1.5} xstyle={chatStyles.assistantBody}>
        {m.text && (
          <StackItem>
            <Markdown density="compact" headingLevelStart={3} isStreaming={streaming} components={markdownComponents}>
              {m.text}
            </Markdown>
            {streaming && <StackItem as="span" xstyle={chatStyles.caret} />}
          </StackItem>
        )}
        {m.role === "assistant" && !m.text && !m.error && streaming && (
          <HStack gap={1}>
            <Badge soft data-testid="chat-pending-badge">
              {t("local-llm.chat.bubble.pending")}
            </Badge>
          </HStack>
        )}
        {m.error && <Banner tier="note" status="warning" title={m.error} />}
      </VStack>

      {!streaming && (m.text || m.stats) && (
        <HStack gap={1} vAlign="center" xstyle={chatStyles.msgActions}>
          {m.stats && <Stats s={m.stats} />}
          <StackItem xstyle={chatStyles.grow} />
          {m.text && (
            <IconButton
              size="ghost-xs"
              variant="ghost"
              ink="muted"
              icon={<Icon icon={isCopied ? SdCheck : SdCopy} size={14} />}
              label={isCopied ? t("local-llm.chat.action.copied-message") : t("local-llm.chat.action.copy-message")}
              tooltip={isCopied ? t("local-llm.chat.action.copied-message") : t("local-llm.chat.action.copy-message")}
              onClick={() => void copy(m.text)}
              data-testid="chat-msg-copy"
            />
          )}
          {isLast && (
            <IconButton
              size="ghost-xs"
              variant="ghost"
              ink="muted"
              icon={<Icon icon={SdRefresh} size={14} />}
              label={t("local-llm.chat.action.regenerate")}
              tooltip={t("local-llm.chat.action.regenerate")}
              onClick={onRegenerate}
              disabled={busy}
              data-testid="chat-msg-regen"
            />
          )}
        </HStack>
      )}
    </VStack>
  );
}

export function LocalChatComposer({
  input,
  busy,
  modelRunning,
  levels,
  effort,
  temp,
  limit,
  onCompositionStart,
  onCompositionEnd,
  isComposing,
  onInputChange,
  onEffortChange,
  onTempChange,
  onLimitChange,
  onSend,
  onStop,
}: {
  input: string;
  busy: boolean;
  modelRunning: boolean;
  levels: string[];
  effort: string;
  temp: string;
  limit: string;
  onCompositionStart: () => void;
  onCompositionEnd: () => void;
  isComposing: () => boolean;
  onInputChange: (next: string) => void;
  onEffortChange: (next: string) => void;
  onTempChange: (next: string) => void;
  onLimitChange: (next: string) => void;
  onSend: () => void;
  onStop: () => void;
}) {
  const { t } = usePluginMessages();
  const tempDisplay = temp.trim() || t("local-llm.chat.params.preset-default");
  const effortDisplay =
    levels.length > 0 ? effort || t("local-llm.chat.params.preset-default") : t("local-llm.chat.params.effort-none");

  return (
    <VStack gap={0} xstyle={chatStyles.composerDock} data-testid="chat-composer">
      <VStack gap={2} xstyle={chatStyles.composerCard}>
        <TextArea
          label={t("local-llm.chat.input.label")}
          isLabelHidden
          value={input}
          placeholder={t("local-llm.chat.input.label")}
          rows={2}
          width="100%"
          onChange={onInputChange}
          onCompositionStart={onCompositionStart}
          onCompositionEnd={onCompositionEnd}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !isComposing()) {
              e.preventDefault();
              onSend();
            }
          }}
          data-testid="chat-input"
        />

        <HStack gap={1.5} vAlign="end" xstyle={chatStyles.composerBar}>
          <HStack gap={1} vAlign="center" wrap="wrap" xstyle={chatStyles.grow}>
            <OptionMenu
              data-testid="chat-temp"
              placement="above"
              alignment="start"
              density="compact"
              panelSurface="solid"
              menuWidth={210}
              header={<MenuGroupHeader>{t("local-llm.chat.params.temperature")}</MenuGroupHeader>}
              value={temp}
              onChange={onTempChange}
              trigger={{
                label: t("local-llm.chat.params.temp-pill", { value: tempDisplay }),
                size: "sm",
                variant: "ghost",
                isDisabled: busy,
              }}
              items={[
                {
                  value: "",
                  label: t("local-llm.chat.params.preset-default"),
                  description: t("local-llm.chat.params.temperature-tooltip"),
                },
                { value: "0.2", label: "0.2", description: t("local-llm.chat.params.temp-stable") },
                { value: "0.7", label: "0.7", description: t("local-llm.chat.params.preset-default") },
                { value: "1.0", label: "1.0", description: t("local-llm.chat.params.temp-creative") },
              ]}
            />

            <OptionMenu
              data-testid="chat-effort"
              placement="above"
              alignment="start"
              density="compact"
              panelSurface="solid"
              menuWidth={210}
              header={<MenuGroupHeader>{t("local-llm.chat.params.effort")}</MenuGroupHeader>}
              value={effort}
              onChange={onEffortChange}
              emptyLabel={t("local-llm.chat.side.effort-none")}
              trigger={{
                label: t("local-llm.chat.params.effort-pill", { value: effortDisplay }),
                size: "sm",
                variant: "ghost",
                isDisabled: busy || levels.length === 0,
              }}
              items={levels.map((lv) => ({ value: lv, label: lv }))}
            />

            <OptionMenu
              data-testid="chat-limit"
              placement="above"
              alignment="start"
              density="compact"
              panelSurface="solid"
              menuWidth={210}
              header={<MenuGroupHeader>{t("local-llm.chat.params.max-tokens")}</MenuGroupHeader>}
              value={limit}
              onChange={onLimitChange}
              trigger={{
                label: t("local-llm.chat.params.limit-pill", { value: limit || "2048" }),
                size: "sm",
                variant: "ghost",
                isDisabled: busy,
              }}
              items={[
                { value: "512", label: "512", description: t("local-llm.chat.params.limit-short") },
                { value: "2048", label: "2048", description: t("local-llm.chat.params.preset-default") },
                { value: "8192", label: "8192", description: t("local-llm.chat.params.limit-long") },
              ]}
            />
          </HStack>

          <StackItem flexNone>
            {busy ? (
              <Button
                size="sm"
                variant="destructive"
                icon={<Icon icon={SdStop} size={14} />}
                onClick={onStop}
                data-testid="chat-stop"
              >
                {t("local-llm.chat.action.stop")}
              </Button>
            ) : (
              <IconButton
                size="sm"
                variant="primary"
                icon={<Icon icon={SdArrowUp} size={16} />}
                label={t("local-llm.chat.action.send")}
                tooltip={modelRunning ? t("local-llm.chat.action.send") : t("local-llm.chat.send.disabled-title")}
                disabled={!input.trim() || !modelRunning}
                onClick={onSend}
                data-testid="chat-send"
              />
            )}
          </StackItem>
        </HStack>
      </VStack>
    </VStack>
  );
}
