import { useMemo } from "react";
import {
  Badge,
  Button,
  Card,
  Divider,
  EmptyState,
  HStack,
  StatusDot,
  Text,
  TextInput,
  VStack,
} from "@soiadeck/ui-system-ts";
import * as stylex from "@stylexjs/stylex";
import { usePluginMessages } from "../../i18n";
import type { ComposerAttachCallback } from "./bridge";
import { browserHostStyles as styles } from "./browser-host.stylex";
import type { BrowserControlMode } from "./types";
import { useBrowserHost } from "./use-browser-host";

export interface BrowserHostPaneProps {
  readonly sessionId: string;
  readonly onAttachToComposer?: ComposerAttachCallback;
  readonly onOpenSession?: (sessionId: string) => void;
}

function controlBadgeVariant(mode: BrowserControlMode): "neutral" | "blue" | "orange" | "purple" {
  if (mode === "human_takeover") return "purple";
  if (mode === "awaiting_human") return "orange";
  if (mode === "agent_active") return "blue";
  return "neutral";
}

function runtimeDotVariant(state: string | undefined): "success" | "warning" | "error" | "neutral" {
  if (state === "ready") return "success";
  if (state === "degraded") return "error";
  if (state === "idle") return "neutral";
  return "warning";
}

export function BrowserHostPane({
  sessionId,
  onAttachToComposer,
  onOpenSession,
}: BrowserHostPaneProps) {
  const { t } = usePluginMessages();

  const messages = useMemo(
    () => ({
      attachSuccess: t("browser-host.attach.success"),
      attachUnavailable: t("browser-host.attach.unavailable"),
      attachError: (reason: string) => t("browser-host.attach.error", { reason }),
      takeoverDone: t("browser-host.control.takeover_done"),
      handbackDone: t("browser-host.control.handback_done"),
      waitCancelled: t("browser-host.control.wait_cancelled"),
      actionFailed: t("browser-host.error.action_failed"),
      loadFailed: t("browser-host.error.load_failed"),
      streamLost: t("browser-host.error.stream_lost"),
      invalidSession: t("browser-host.session.invalid"),
    }),
    [t],
  );

  const vm = useBrowserHost({
    initialSessionId: sessionId,
    onAttachToComposer,
    onOpenSession,
    messages,
  });

  const controlLabel = (mode: BrowserControlMode): string => {
    if (mode === "human_takeover") return t("browser-host.control.human_takeover");
    if (mode === "awaiting_human") return t("browser-host.control.awaiting_human");
    if (mode === "agent_active") return t("browser-host.control.agent_active");
    return t("browser-host.control.idle");
  };

  const runtimeLabel = vm.loadingRuntime
    ? t("browser-host.runtime.loading")
    : vm.runtimeStatus?.state === "ready"
      ? t("browser-host.runtime.ready")
      : vm.runtimeStatus?.state === "degraded"
        ? t("browser-host.runtime.degraded")
        : t("browser-host.runtime.idle");

  const frameSizeText =
    vm.frame?.width && vm.frame?.height
      ? `${vm.frame.width}×${vm.frame.height}`
      : t("browser-host.preview.unknown_size");

  const isTakeover = vm.sessionState.mode === "human_takeover";
  const isWaiting = vm.sessionState.mode === "awaiting_human";

  return (
    <div {...stylex.props(styles.root)} data-testid="browser-host-panel">
      <Card variant="flat" xstyle={styles.headerCard}>
        <VStack gap={2}>
          <HStack gap={2} align="center" wrap="wrap">
            <StatusDot variant={runtimeDotVariant(vm.runtimeStatus?.state)} label={runtimeLabel} />
            <Text xstyle={styles.headerTitle}>{t("browser-host.panel.title")}</Text>
            <Badge label={runtimeLabel} variant={vm.runtimeStatus?.state === "degraded" ? "red" : "neutral"} />
            <Badge
              label={t("browser-host.runtime.counts", {
                sessions: String(vm.runtimeStatus?.active_sessions ?? 0),
                tabs: String(vm.runtimeStatus?.active_tabs ?? 0),
              })}
              variant="neutral"
            />
            {vm.runtimeStatus?.runtime_version ? (
              <Text xstyle={styles.metaText}>
                {t("browser-host.runtime.version", { version: vm.runtimeStatus.runtime_version })}
              </Text>
            ) : null}
          </HStack>

          <HStack gap={2} align="center" wrap="wrap">
            <div {...stylex.props(styles.sessionInputWrap)}>
              <TextInput
                aria-label={t("browser-host.session.input_label")}
                placeholder={t("browser-host.session.input_placeholder")}
                value={vm.sessionDraft}
                onChange={(event) => vm.setSessionDraft(event.target.value)}
              />
            </div>
            <Button
              variant="secondary"
              size="sm"
              onClick={() => vm.switchSession(vm.sessionDraft)}
            >
              {t("browser-host.action.switch_session")}
            </Button>
            <Button variant="secondary" size="sm" onClick={vm.refresh}>
              {t("browser-host.action.refresh")}
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={vm.busyAction !== null}
              onClick={() => {
                void vm.reloadPage();
              }}
            >
              {t("browser-host.action.reload_page")}
            </Button>
          </HStack>
        </VStack>
      </Card>

      {vm.notice ? (
        <div
          {...stylex.props(styles.noticeBanner, vm.notice.tone === "warn" ? styles.noticeBannerWarn : null)}
          role="status"
          data-testid="browser-host-notice"
        >
          <Text>{vm.notice.text}</Text>
        </div>
      ) : null}

      {vm.streamLost ? (
        <div {...stylex.props(styles.noticeBanner, styles.noticeBannerWarn)} role="status">
          <Text>{t("browser-host.error.stream_lost")}</Text>
        </div>
      ) : null}

      <div {...stylex.props(styles.bodyGrid)}>
        <Card variant="flat" xstyle={styles.tabsColumn}>
          <Text xstyle={styles.sectionTitle}>{t("browser-host.tabs.section_title")}</Text>
          <Divider tone="soft" />
          {vm.tabs.length === 0 ? (
            <EmptyState
              isCompact
              title={t("browser-host.tabs.empty_title")}
              description={t("browser-host.tabs.empty_body")}
            />
          ) : (
            <div {...stylex.props(styles.tabList)} data-testid="browser-host-tab-list">
              {vm.tabs.map((tab) => (
                <div
                  key={`${tab.session_id}:${tab.page_id ?? "active"}`}
                  {...stylex.props(styles.tabCard, tab.active ? styles.tabCardActive : null)}
                >
                  <HStack gap={2} align="center" wrap="wrap">
                    <Text xstyle={styles.tabTitle}>
                      {tab.title || t("browser-host.tabs.untitled")}
                    </Text>
                    {tab.active ? (
                      <Badge label={t("browser-host.tabs.active")} variant="blue" />
                    ) : null}
                  </HStack>
                  <Text xstyle={styles.tabUrl}>{tab.url || "about:blank"}</Text>
                  <HStack gap={2} align="center" wrap="wrap">
                    <Badge label={controlLabel(tab.mode)} variant={controlBadgeVariant(tab.mode)} />
                    <Text xstyle={styles.metaText}>{tab.session_id}</Text>
                    {!tab.active ? (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => vm.switchSession(tab.session_id)}
                      >
                        {t("browser-host.action.switch_session")}
                      </Button>
                    ) : null}
                  </HStack>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card variant="flat" xstyle={styles.previewColumn}>
          <HStack gap={2} align="center" wrap="wrap">
            <Text xstyle={styles.sectionTitle}>{t("browser-host.preview.section_title")}</Text>
            {vm.frame ? (
              <Text xstyle={styles.metaText}>
                {t("browser-host.preview.frame_meta", {
                  seq: String(vm.frame.seq),
                  size: frameSizeText,
                })}
              </Text>
            ) : null}
          </HStack>
          <Divider tone="soft" />
          <div {...stylex.props(styles.previewSurface)} data-testid="browser-host-preview">
            {vm.previewData ? (
              <img
                src={vm.previewData.dataUrl}
                alt={t("browser-host.preview.alt")}
                {...stylex.props(styles.previewImage)}
              />
            ) : vm.streamConnected ? (
              <EmptyState
                isCompact
                title={t("browser-host.preview.loading_title")}
                description={t("browser-host.preview.loading_body")}
              />
            ) : (
              <EmptyState
                isCompact
                title={t("browser-host.preview.empty_title")}
                description={t("browser-host.preview.empty_body")}
              />
            )}
          </div>
          <HStack gap={2} align="center" wrap="wrap">
            <div {...stylex.props(styles.noteInputWrap)}>
              <TextInput
                aria-label={t("browser-host.attach.note_label")}
                placeholder={t("browser-host.attach.note_placeholder")}
                value={vm.attachNote}
                onChange={(event) => vm.setAttachNote(event.target.value)}
              />
            </div>
            <Button
              variant="primary"
              size="sm"
              disabled={!vm.previewData || vm.attaching}
              onClick={() => {
                void vm.attachScreenshot();
              }}
            >
              {vm.attaching ? t("browser-host.action.attaching") : t("browser-host.action.attach")}
            </Button>
          </HStack>
        </Card>
      </div>

      <Card variant="flat" xstyle={styles.controlFooter}>
        <HStack gap={2} align="center" wrap="wrap">
          <Text xstyle={styles.sectionTitle}>{t("browser-host.control.section_title")}</Text>
          <Badge
            label={controlLabel(vm.sessionState.mode)}
            variant={controlBadgeVariant(vm.sessionState.mode)}
          />
          {!isTakeover ? (
            <Button
              variant="primary"
              size="sm"
              disabled={vm.busyAction !== null}
              onClick={() => {
                void vm.runControl("takeover");
              }}
            >
              {t("browser-host.action.takeover")}
            </Button>
          ) : (
            <Button
              variant="secondary"
              size="sm"
              disabled={vm.busyAction !== null}
              onClick={() => {
                void vm.runControl("handback");
              }}
            >
              {t("browser-host.action.handback")}
            </Button>
          )}
          {isWaiting ? (
            <Button
              variant="outline"
              size="sm"
              disabled={vm.busyAction !== null}
              onClick={() => {
                void vm.runControl("cancel_wait");
              }}
            >
              {t("browser-host.action.cancel_wait")}
            </Button>
          ) : null}
        </HStack>
      </Card>
    </div>
  );
}
