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
  type BadgeProps,
  type StatusDotVariant,
} from "@soiadeck/ui-system-ts";
import type { PluginT } from "../../i18n";
import {
  isStartFailedState,
  resolveEffectiveModelState,
  type ModelOpEntry,
} from "../../lib/model-lifecycle";
import type { Model } from "../../types/dto";
import { STATE_BADGE_VARIANT, STATE_LABEL, STATE_VARIANT, buildHeaderMetaItems } from "./model-detail-format";
import { modelDetailStyles as s } from "./model-detail.stylex";

const DETAIL_STATE_LABEL: Record<string, Parameters<PluginT>[0]> = {
  ...STATE_LABEL,
  starting: "local-llm.model-detail.state.starting",
  stopping: "local-llm.model-detail.state.stopping",
  failed: "local-llm.model-detail.state.start-failed",
};

const DETAIL_STATE_VARIANT: Record<string, StatusDotVariant> = {
  ...STATE_VARIANT,
  starting: "accent",
  stopping: "warning",
  failed: "error",
};

const DETAIL_STATE_BADGE_VARIANT: Record<string, BadgeProps["variant"]> = {
  ...STATE_BADGE_VARIANT,
  starting: "blue",
  stopping: "orange",
  failed: "red",
};

export function ModelDetailStatus({
  detail,
  op,
  t,
}: {
  detail: Model | null;
  op?: ModelOpEntry | null;
  t: PluginT;
}) {
  if (!detail) return null;
  const startFailed = isStartFailedState(op, detail.state, detail.active_operation);
  const effectiveState = startFailed
    ? "failed"
    : resolveEffectiveModelState(detail.state, detail.active_operation, op);
  const stateLabel = DETAIL_STATE_LABEL[effectiveState] ? t(DETAIL_STATE_LABEL[effectiveState]) : effectiveState;
  const isPulsing =
    effectiveState === "running" ||
    effectiveState === "starting" ||
    effectiveState === "stopping" ||
    effectiveState === "loading" ||
    effectiveState === "downloading";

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
        variant={DETAIL_STATE_BADGE_VARIANT[effectiveState] ?? "neutral"}
        data-testid="model-detail-state-badge"
        data-model-state={effectiveState}
        icon={
          <StatusDot
            variant={DETAIL_STATE_VARIANT[effectiveState] ?? "neutral"}
            size="compact"
            isPulsing={isPulsing}
            label={stateLabel}
            xstyle={effectiveState === "referenced" ? s.stateReferenced : undefined}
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
  const canChatOrTest = isRunning && Boolean(cfg) && busy === null;
  const startLabel =
    busy === "start"
      ? detail?.state === "loading"
        ? t("local-llm.model-detail.action.loading")
        : t("local-llm.model-detail.action.starting")
      : t("local-llm.model-detail.action.start");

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
            leading={busy === "stop" ? <Spinner size="sm" aria-hidden="true" /> : <SdStop size={14} aria-hidden="true" />}
            onClick={() => setConfirmStop(true)}
            disabled={busy !== null || !cfg}
            aria-busy={busy === "stop"}
            data-testid="model-detail-stop-btn"
          >
            {busy === "stop" ? t("local-llm.model-detail.action.stopping") : t("local-llm.model-detail.action.stop")}
          </Button>
        )
      ) : (
        <Button
          size="sm"
          variant="primary"
          leading={busy === "start" ? <Spinner size="sm" aria-hidden="true" /> : <SdPlay size={14} aria-hidden="true" />}
          onClick={() => onAct("start")}
          disabled={busy !== null || !cfg || detail?.runnable === false}
          aria-busy={busy === "start"}
          title={detail?.runnable === false ? (detail.unsupported_reason ?? undefined) : undefined}
          data-testid="model-detail-start-btn"
        >
          {startLabel}
        </Button>
      )}
      <Button
        size="sm"
        variant="secondary"
        leading={busy === "test" ? <Spinner size="sm" aria-hidden="true" /> : <SdBeaker size={14} aria-hidden="true" />}
        onClick={onTest}
        disabled={busy !== null || !canChatOrTest}
        aria-busy={busy === "test"}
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
