import { Fragment } from "react";
import {
  Badge,
  Button,
  HStack,
  SdBeaker,
  SdBulb,
  SdChat,
  SdDoc,
  SdPlay,
  SdRefresh,
  SdStar,
  SdStop,
  Spinner,
  StatusDot,
  Text,
} from "@soiadeck/ui-system-ts";
import type { PluginT } from "../../i18n";
import type { Model } from "../../types/dto";
import { STATE_BADGE_VARIANT, STATE_LABEL, STATE_VARIANT, buildHeaderMetaItems } from "./model-detail-format";
import { modelDetailStyles as s } from "./model-detail.stylex";

export function ModelDetailStatus({ detail, t }: { detail: Model | null; t: PluginT }) {
  if (!detail) return null;
  const stateLabel = STATE_LABEL[detail.state] ? t(STATE_LABEL[detail.state]) : detail.state;
  const isPulsing = detail.state === "running" || detail.state === "loading" || detail.state === "downloading";

  return (
    <HStack as="span" xstyle={s.headerTags} data-testid="model-detail-status-tags">
      {detail.recommended && (
        <Badge tier="chip" variant="orange" icon={<SdStar size={12} aria-hidden="true" />}>
          {t("local-llm.model-detail.badge.recommended")}
        </Badge>
      )}
      {detail.supports_thinking && (
        <Badge tier="chip" variant="purple" icon={<SdBulb size={12} aria-hidden="true" />}>
          {t("local-llm.model-detail.badge.thinking")}
        </Badge>
      )}
      <Badge
        tier="status"
        variant={STATE_BADGE_VARIANT[detail.state] ?? "neutral"}
        data-testid="model-detail-state-badge"
        icon={
          <StatusDot
            variant={STATE_VARIANT[detail.state] ?? "neutral"}
            size="compact"
            isPulsing={isPulsing}
            label={stateLabel}
            xstyle={detail.state === "referenced" ? s.stateReferenced : undefined}
          />
        }
      >
        {stateLabel}
      </Badge>
    </HStack>
  );
}

export function ModelDetailMeta({ detail, refreshedAt }: { detail: Model | null; refreshedAt?: string }) {
  const items = [...buildHeaderMetaItems(detail), ...(refreshedAt ? [refreshedAt] : [])];
  if (items.length === 0) return null;
  return (
    <HStack gap={0} xstyle={s.headerMeta} data-testid="model-detail-meta">
      {items.map((item, idx) => (
        <Fragment key={`${item}-${idx}`}>
          {idx > 0 && (
            <Text as="span" type="supporting" color="secondary" xstyle={s.headerMetaSep}>
              ·
            </Text>
          )}
          <Text as="span" type="supporting" color="secondary" xstyle={idx === 0 ? s.headerMetaPath : undefined}>
            {item}
          </Text>
        </Fragment>
      ))}
    </HStack>
  );
}

export function ModelDetailActions({
  name,
  detail,
  loading,
  rescanning = false,
  busy,
  confirmStop,
  setConfirmStop,
  onTest,
  onAct,
  onReload,
  onOpen,
  t,
}: {
  name: string;
  detail: Model | null;
  loading: boolean;
  rescanning?: boolean;
  busy: "test" | "start" | "stop" | null;
  confirmStop: boolean;
  setConfirmStop: (v: boolean) => void;
  onTest: () => void;
  onAct: (kind: "start" | "stop") => void;
  onReload: (force?: boolean) => void;
  onOpen?: (sub: "chat" | "logs", arg: string) => void;
  t: PluginT;
}) {
  const cfg = detail?.config;
  const isRunning = Boolean(detail?.running);
  const canChatOrTest = isRunning && Boolean(cfg);

  return (
    <>
      {isRunning ? (
        confirmStop ? (
          <>
            <Button
              size="sm"
              variant="destructive"
              onClick={() => onAct("stop")}
              disabled={busy !== null}
              data-testid="model-detail-confirm-stop-btn"
            >
              {t("local-llm.model-detail.action.confirm-stop")}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setConfirmStop(false)}
              data-testid="model-detail-cancel-stop-btn"
            >
              {t("local-llm.model-detail.action.cancel")}
            </Button>
          </>
        ) : (
          <Button
            size="sm"
            variant="secondary"
            leading={<SdStop size={14} aria-hidden="true" />}
            onClick={() => setConfirmStop(true)}
            disabled={busy !== null || !cfg}
            data-testid="model-detail-stop-btn"
          >
            {busy === "stop" ? t("local-llm.model-detail.action.stopping") : t("local-llm.model-detail.action.stop")}
          </Button>
        )
      ) : (
        <Button
          size="sm"
          variant="primary"
          leading={<SdPlay size={14} aria-hidden="true" />}
          onClick={() => onAct("start")}
          disabled={busy !== null || !cfg || detail?.runnable === false}
          title={detail?.runnable === false ? (detail.unsupported_reason ?? undefined) : undefined}
          data-testid="model-detail-start-btn"
        >
          {busy === "start" ? t("local-llm.model-detail.action.starting") : t("local-llm.model-detail.action.start")}
        </Button>
      )}
      <Button
        size="sm"
        variant="secondary"
        leading={<SdBeaker size={14} aria-hidden="true" />}
        onClick={onTest}
        disabled={busy !== null || !canChatOrTest}
        title={t("local-llm.model-detail.action.test-title")}
        data-testid="model-detail-test-btn"
      >
        {busy === "test" ? t("local-llm.model-detail.action.testing") : t("local-llm.model-detail.action.test")}
      </Button>
      <Button
        size="sm"
        variant="secondary"
        leading={<SdChat size={14} aria-hidden="true" />}
        onClick={() => cfg && onOpen?.("chat", cfg)}
        disabled={!canChatOrTest || !onOpen}
        data-testid="model-detail-chat-btn"
      >
        {t("local-llm.model-detail.action.chat")}
      </Button>
      <Button
        size="sm"
        variant="secondary"
        leading={<SdDoc size={14} aria-hidden="true" />}
        onClick={() => onOpen?.("logs", name)}
        disabled={!onOpen}
        data-testid="model-detail-logs-btn"
      >
        {t("local-llm.model-detail.action.logs")}
      </Button>
      <Button
        size="sm"
        variant="ghost"
        leading={rescanning ? <Spinner size="sm" aria-hidden="true" /> : <SdRefresh size={14} aria-hidden="true" />}
        onClick={() => onReload(true)}
        disabled={loading}
        aria-busy={rescanning}
        title={t("local-llm.model-detail.action.rescan-title")}
        data-testid="model-detail-rescan-btn"
      >
        {rescanning ? t("local-llm.model-detail.action.rescanning") : t("local-llm.model-detail.action.rescan")}
      </Button>
    </>
  );
}
