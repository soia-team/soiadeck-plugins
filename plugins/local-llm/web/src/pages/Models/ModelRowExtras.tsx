import {
  Badge,
  Banner,
  Button,
  EmptyState,
  HStack,
  Icon,
  IconButton,
  ProgressBar,
  SdBeaker,
  SdChat,
  SdChevronRight,
  SdCube,
  SdLog,
  SdPlay,
  SdStop,
  SdTrash,
  Spinner,
  Text,
  Tooltip,
  VStack,
  formatBytes,
  formatDuration,
} from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import {
  isActiveOpPhase,
  isStartFailedState,
  isStartTransitionActive,
  isStopTransitionActive,
  type ModelOpEntry,
} from "../../lib/model-lifecycle";
import type { MarketLocal, Model, ModelLastTest } from "../../types/dto";
import { modelsStyles } from "./models.stylex";
import { modelsSummaryStyles as s } from "./models-summary.stylex";

export function residentBytesOf(m: Model): number | null {
  if (m.resident_bytes != null) return m.resident_bytes;
  if (m.runtime?.rss_bytes != null) return m.runtime.rss_bytes;
  if (m.runtime?.rss_mb != null) return Math.round(m.runtime.rss_mb * 1024 * 1024);
  return null;
}

export function modelToUninstallLocal(m: Model): MarketLocal {
  return {
    name: m.name,
    path: m.path || null,
    size_bytes: m.size_bytes ?? null,
    size_human: m.size || null,
    files: m.files ?? 0,
    running: m.running ? true : m.state === "stopped" ? false : null,
    state: m.state,
    blocked_reason: null,
    installed_at: null,
  };
}

export function ModelResidentSub({ m }: { m: Model }) {
  const { t, locale } = usePluginMessages();
  const active = Boolean(m.running) || m.state === "running" || m.state === "loading" || m.state === "referenced";
  if (!active) return null;
  const bytes = residentBytesOf(m);
  return (
    <Text
      as="div"
      display="block"
      type="supporting"
      color="secondary"
      hasTabularNumbers
      hasTruncateTooltip={false}
      xstyle={s.rowSubMetric}
      data-testid="models-resident-memory"
    >
      {t("local-llm.models.row.resident", {
        size: bytes != null ? formatBytes(bytes, { locale, style: "binary" }) : "—",
      })}
    </Text>
  );
}

export function ModelDownloadProgressCell({ m }: { m: Model }) {
  const { t, locale } = usePluginMessages();
  const dp = m.download_progress;
  if (!dp || dp.bytes_done == null) {
    return (
      <Text as="div" display="block" type="supporting" color="secondary" data-testid="models-download-progress">
        —
      </Text>
    );
  }
  const total = dp.bytes_total ?? (m.size_bytes > 0 ? m.size_bytes : null);
  const pct = total && total > 0 ? Math.min(100, (dp.bytes_done / total) * 100) : null;
  const doneText = formatBytes(dp.bytes_done, { locale, style: "compact" });
  const totalText = total && total > 0 ? formatBytes(total, { locale, style: "compact" }) : "—";
  const etaText = dp.eta_seconds != null ? formatDuration(dp.eta_seconds, { locale }) : null;

  return (
    <VStack xstyle={s.downloadWrap} data-testid="models-download-progress">
      <ProgressBar
        label={m.name}
        isLabelHidden
        size="thin"
        fillTone={dp.state === "verifying" ? "cyan" : "accent"}
        value={pct ?? 0}
        max={100}
        isIndeterminate={pct == null}
      />
      <Text as="div" display="block" type="supporting" color="secondary" hasTabularNumbers>
        {[
          t("local-llm.models.row.download-progress", { done: doneText, total: totalText }),
          etaText ? t("local-llm.models.row.download-eta", { eta: etaText }) : null,
        ]
          .filter(Boolean)
          .join(" · ")}
      </Text>
    </VStack>
  );
}

export function ModelRowLastTest({ test }: { test: ModelLastTest }) {
  const { t, locale } = usePluginMessages();
  const stamp = new Date(test.ts * 1000).toLocaleString(locale, {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
  const metric = test.ok
    ? test.tok_s != null
      ? `${test.tok_s.toFixed(1)} tok/s`
      : t("local-llm.models.summary-card.last-test.pass")
    : t("local-llm.models.summary-card.last-test.fail");
  return (
    <Text
      as="div"
      display="block"
      type="supporting"
      color="secondary"
      hasTruncateTooltip={false}
      textWrap="pretty"
      data-testid="models-row-last-test"
    >
      {`${stamp} · ${metric}`}
    </Text>
  );
}

export function ModelsActionMessage({
  msg,
  onClear,
  onOpenLogs,
  onRetry,
}: {
  msg: {
    text: string;
    bad?: boolean;
    error?: unknown;
    logModel?: string;
    retryAction?: { kind: "start" | "stop" | "test"; config: string; name: string };
  } | null;
  onClear: () => void;
  onOpenLogs?: (name: string) => void;
  onRetry?: (target: { kind: "start" | "stop" | "test"; config: string; name: string }) => void;
}) {
  const { t } = usePluginMessages();
  if (!msg) return null;
  const hasActions = Boolean(msg.bad && ((msg.logModel && onOpenLogs) || (msg.retryAction && onRetry)));
  return (
    <Banner
      tier="note"
      status={msg.bad ? "error" : "info"}
      title={msg.text}
      endContent={
        hasActions ? (
          <HStack gap={1.5}>
            {msg.retryAction && onRetry && (
              <Button
                size="sm"
                variant="primary"
                onClick={() => onRetry(msg.retryAction!)}
                data-testid="models-message-retry"
              >
                {t("local-llm.models.action.retry")}
              </Button>
            )}
            {msg.logModel && onOpenLogs && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => onOpenLogs(msg.logModel!)}
                data-testid="models-message-logs"
              >
                {t("local-llm.models.title.logs")}
              </Button>
            )}
          </HStack>
        ) : undefined
      }
      isDismissable
      onDismiss={onClear}
      dismissLabel={t("local-llm.models.action.dismiss")}
      data-testid="models-message"
    />
  );
}

export function ModelsEmptySection({
  hasAny,
  hasError,
  onOpenManageDir,
  onClearFilter,
}: {
  hasAny: boolean;
  hasError: boolean;
  onOpenManageDir: () => void;
  onClearFilter: () => void;
}) {
  const { t } = usePluginMessages();
  if (hasError && !hasAny) return null;
  if (!hasAny) {
    return (
      <EmptyState
        appearance="card"
        iconTile
        icon={<SdCube size={18} />}
        title={t("local-llm.models.empty.none.title")}
        description={t("local-llm.models.empty.none.description")}
        actions={
          <Button size="sm" variant="secondary" onClick={onOpenManageDir} data-testid="models-empty-manage-dir">
            {t("local-llm.models.empty.none.action")}
          </Button>
        }
        xstyle={modelsStyles.emptyTitleScale}
        data-testid="models-empty"
      />
    );
  }
  return (
    <EmptyState
      icon={<Icon name="host" size="lg" />}
      title={t("local-llm.models.list.empty")}
      description={t("local-llm.models.empty.filtered.description")}
      actions={
        <Button size="md" variant="secondary" onClick={onClearFilter} data-testid="models-empty-clear">
          {t("local-llm.models.empty.filtered.action")}
        </Button>
      }
      xstyle={modelsStyles.empty}
    />
  );
}

export function ModelRowActions({
  m,
  op,
  busy,
  onConfirm,
  onAct,
  onTest,
  onUninstall,
  onOpen,
}: {
  m: Model;
  op?: ModelOpEntry | null;
  busy: boolean;
  onConfirm: () => void;
  onAct: (kind: "start" | "stop", config: string, name: string) => void;
  onTest: (config: string, name: string) => void;
  onUninstall: () => void;
  onOpen: (sub: "detail" | "chat" | "logs", name: string) => void;
}) {
  const { t } = usePluginMessages();
  const rt = m.running;
  const cfg = m.config;
  const starting = isStartTransitionActive(op, m.state, m.active_operation);
  const stopping = isStopTransitionActive(op, m.active_operation);
  const testing = Boolean(op && op.kind === "test" && isActiveOpPhase(op.phase));
  const startFailed = isStartFailedState(op, m.state, m.active_operation);
  const isBusy = busy || starting || stopping || testing;
  const busyLabel = starting
    ? op?.phase === "loading" || (!op && m.state === "loading")
      ? t("local-llm.models.action.loading")
      : t("local-llm.models.action.starting")
    : stopping
      ? t("local-llm.models.action.stopping")
      : testing
        ? t("local-llm.models.action.testing")
        : t("local-llm.models.action.processing");
  const blockedUninstall =
    starting || stopping || m.state === "running" || m.state === "loading"
      ? t("local-llm.uninstall-dialog.state.running")
      : m.state === "referenced"
        ? t("local-llm.uninstall-dialog.state.referenced")
        : m.state === "downloading"
          ? t("local-llm.uninstall-dialog.state.downloading")
          : m.state === "checking"
            ? t("local-llm.uninstall-dialog.state.checking")
            : m.state === "unknown"
              ? t("local-llm.uninstall-dialog.state.unknown")
              : null;
  const uninstallDisabled = isBusy || Boolean(blockedUninstall);
  const uninstallTitle = blockedUninstall || t("local-llm.models.title.uninstall");
  return (
    <>
      {!cfg ? (
        <Tooltip content={t("local-llm.models.row.no-config-title")}>
          <Badge tier="tag" variant="neutral" data-testid="models-no-config-badge">
            {t("local-llm.models.row.no-config")}
          </Badge>
        </Tooltip>
      ) : isBusy ? (
        <Button
          variant="secondary"
          size="sm"
          disabled
          aria-busy="true"
          leading={<Spinner size="sm" aria-hidden="true" />}
          xstyle={modelsStyles.actionButton}
          data-testid={starting ? "models-action-starting" : stopping ? "models-action-stopping" : "models-action-busy"}
        >
          {busyLabel}
        </Button>
      ) : rt ? (
        <Button
          variant="secondary"
          size="sm"
          leading={<SdStop size={14} aria-hidden="true" />}
          xstyle={modelsStyles.actionButton}
          onClick={onConfirm}
          data-testid="models-action-stop"
        >
          {t("local-llm.models.action.stop")}
        </Button>
      ) : m.runnable === false ? (
        <Tooltip content={m.unsupported_reason || t("local-llm.models.row.unsupported")}>
          <Badge tier="tag" variant="warning" data-testid="models-unsupported-badge">
            {t("local-llm.models.row.unsupported")}
          </Badge>
        </Tooltip>
      ) : (
        <Button
          variant="primary"
          size="sm"
          leading={<SdPlay size={14} aria-hidden="true" />}
          xstyle={modelsStyles.actionButton}
          onClick={() => onAct("start", cfg, m.name)}
          data-testid={startFailed ? "models-action-retry" : "models-action-start"}
        >
          {startFailed ? t("local-llm.models.action.retry") : t("local-llm.models.action.start")}
        </Button>
      )}
      {rt && cfg && (
        <Tooltip content={t("local-llm.models.title.test")}>
          <IconButton
            size="ghost-xs"
            variant="ghost"
            ink="muted"
            icon={<SdBeaker size={14} />}
            label={t("local-llm.models.title.test")}
            disabled={isBusy}
            onClick={() => onTest(cfg, m.name)}
            data-testid="models-action-test"
          />
        </Tooltip>
      )}
      {rt && cfg && (
        <Tooltip content={t("local-llm.models.title.chat")}>
          <IconButton
            size="ghost-xs"
            variant="ghost"
            ink="muted"
            icon={<SdChat size={14} />}
            label={t("local-llm.models.title.chat")}
            disabled={isBusy}
            onClick={() => onOpen("chat", cfg)}
            data-testid="models-action-chat"
          />
        </Tooltip>
      )}
      {cfg && (
        <Tooltip content={t("local-llm.models.title.logs")}>
          <IconButton
            size="ghost-xs"
            variant="ghost"
            ink="muted"
            icon={<SdLog size={14} />}
            label={t("local-llm.models.title.logs")}
            onClick={() => onOpen("logs", m.name)}
            data-testid="models-action-logs"
          />
        </Tooltip>
      )}
      {cfg && (
        <Tooltip content={t("local-llm.models.title.open-detail")}>
          <IconButton
            size="ghost-xs"
            variant="ghost"
            ink="muted"
            icon={<SdChevronRight size={14} />}
            label={t("local-llm.models.title.open-detail")}
            onClick={() => onOpen("detail", m.name)}
            data-testid="models-action-detail"
          />
        </Tooltip>
      )}
      <Tooltip content={uninstallTitle}>
        <IconButton
          size="ghost-xs"
          variant="ghost"
          ink="muted"
          icon={<SdTrash size={14} />}
          label={uninstallTitle}
          disabled={uninstallDisabled}
          onClick={onUninstall}
          data-testid="models-uninstall"
        />
      </Tooltip>
    </>
  );
}
