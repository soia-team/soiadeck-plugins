import { useState } from "react";
import { Banner, Grid, SideDrawer, StackItem, VStack } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { useModelsSlot } from "../../state/store";
import { buildChatExportMarkdown, computeSessionTelemetry, downloadChatMarkdown, shortModelLabel } from "./chat-format";
import { chatStyles } from "./chat.stylex";
import { Bubble, LocalChatComposer } from "./ChatMessageParts";
import { ChatSessionsCard } from "./ChatSessionsCard";
import { ChatEmptyStage, ChatTopbar } from "./ChatStageParts";
import { pickChatModel } from "./payload";
import { useLocalChatStream } from "./use-local-chat-stream";

export function Chat({ config, onBack }: { config: string; onBack: () => void }) {
  const { t, locale } = usePluginMessages();
  const models = useModelsSlot();
  const model = pickChatModel(models.data, config);
  const modelRunning = !!model?.running;
  const [drawerOpen, setDrawerOpen] = useState(false);

  const {
    caps,
    capsErr,
    effort,
    setEffort,
    temp,
    setTemp,
    limit,
    setLimit,
    sessions,
    curId,
    msgs,
    input,
    setInput,
    busy,
    streamRef,
    onScroll,
    onCompositionStart,
    onCompositionEnd,
    isComposing,
    stop,
    send,
    regenerate,
    selectSession,
    newSession,
    clearCurrentSession,
  } = useLocalChatStream({ config, model, modelRunning, t });

  const levels = caps?.caps.effort ? (caps.caps.values ?? []) : [];
  const telemetry = computeSessionTelemetry(msgs);
  const displayName = model?.name ?? config;
  const shortName = shortModelLabel(displayName);
  const activePort = caps?.port ?? model?.port ?? "—";
  const userTurns = msgs.filter((m) => m.role === "user").length;
  const summaryUsage = telemetry.realTok
    ? t("local-llm.chat.meta.usage-tokens", {
        input: telemetry.totalIn.toLocaleString(locale),
        output: telemetry.totalOut.toLocaleString(locale),
      })
    : t("local-llm.chat.meta.usage-chunks", { rate: telemetry.chunkRate ?? 0 });

  function exportChat() {
    const md = buildChatExportMarkdown({
      modelName: displayName,
      caps,
      effort,
      msgs,
      locale,
      t,
    });
    downloadChatMarkdown(`${displayName}${t("local-llm.chat.export.filename-suffix")}`, md);
  }

  return (
    <>
      <Grid xstyle={chatStyles.frame} data-testid="chat-2col">
        <VStack as="aside" gap={0} xstyle={chatStyles.sessionsRail} data-testid="chat-sessions">
          <ChatSessionsCard
            sessions={sessions}
            curId={curId}
            busy={busy}
            realTok={telemetry.realTok}
            hasCompletedTurns={telemetry.doneTurns.length > 0}
            onSelect={selectSession}
            onNewSession={newSession}
          />
        </VStack>

        <VStack gap={0} xstyle={chatStyles.mainPane} data-testid="chat-shell">
          <ChatTopbar
            model={model}
            displayName={displayName}
            modelRunning={modelRunning}
            capsReady={Boolean(caps)}
            capsPort={caps?.port}
            capsErr={capsErr}
            hasCompletedTurns={telemetry.doneTurns.length > 0}
            userTurns={userTurns}
            summaryUsage={summaryUsage}
            busy={busy}
            hasMessages={msgs.length > 0}
            onBack={onBack}
            onOpenDrawer={() => setDrawerOpen(true)}
            onExport={exportChat}
            onClear={clearCurrentSession}
            onNewSession={newSession}
          />

          {capsErr && (
            <StackItem xstyle={chatStyles.errorWrap}>
              <Banner tier="note" status="error" title={t("local-llm.chat.meta.caps-failed", { error: capsErr })} />
            </StackItem>
          )}

          <VStack gap={0} xstyle={chatStyles.stream} ref={streamRef} onScroll={onScroll} data-testid="chat-stream">
            <VStack gap={4} xstyle={chatStyles.readingCol}>
              {msgs.length === 0 ? (
                <ChatEmptyStage
                  modelRunning={modelRunning}
                  displayName={displayName}
                  shortName={shortName}
                  activePort={activePort}
                  usage={model?.usage}
                  busy={busy}
                  onSelectPrompt={(prompt) => void send(prompt)}
                  onBack={onBack}
                />
              ) : (
                msgs.map((m, i) => (
                  <Bubble
                    key={i}
                    m={m}
                    modelLabel={shortName}
                    isLast={i === msgs.length - 1}
                    streaming={busy && i === msgs.length - 1}
                    busy={busy}
                    onRegenerate={() => void regenerate()}
                  />
                ))
              )}
            </VStack>
          </VStack>

          <LocalChatComposer
            input={input}
            busy={busy}
            modelRunning={modelRunning}
            levels={levels}
            effort={effort}
            temp={temp}
            limit={limit}
            onCompositionStart={onCompositionStart}
            onCompositionEnd={onCompositionEnd}
            isComposing={isComposing}
            onInputChange={setInput}
            onEffortChange={setEffort}
            onTempChange={setTemp}
            onLimitChange={setLimit}
            onSend={() => void send()}
            onStop={stop}
          />
        </VStack>
      </Grid>

      <SideDrawer
        side="start"
        width={280}
        isOpen={drawerOpen}
        onOpenChange={setDrawerOpen}
        aria-label={t("local-llm.chat.sessions.title")}
        data-testid="chat-sessions-drawer"
      >
        <ChatSessionsCard
          inDrawer
          sessions={sessions}
          curId={curId}
          busy={busy}
          realTok={telemetry.realTok}
          hasCompletedTurns={telemetry.doneTurns.length > 0}
          onClose={() => setDrawerOpen(false)}
          onSelect={(id) => {
            selectSession(id);
            setDrawerOpen(false);
          }}
          onNewSession={() => {
            newSession();
            setDrawerOpen(false);
          }}
        />
      </SideDrawer>
    </>
  );
}
