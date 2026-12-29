import type { StyleXStyles } from "@stylexjs/stylex";
import { Badge, Button, Grid, HStack, Sparkline, StackItem, StatusDot, Text } from "@soiadeck/ui-system-ts";
import { FIT_LABEL_KEYS } from "../../i18n/fit-labels";
import { usePluginMessages } from "../../i18n";
import type { MessageKey } from "../../i18n/generated/messages.js";
import {
  MODEL_STATE_COLOR,
  MODEL_STATE_DOT,
  MODEL_STATE_LABEL_KEY,
  isPulsingModelState,
  type DisplayModelState,
} from "../../lib/model-state-badge";
import {
  formatElapsedSeconds,
  isActiveOpPhase,
  isAnyModelBusy,
  isStartFailedState,
  resolveEffectiveModelState,
  type ModelOpEntry,
} from "../../lib/model-lifecycle";
import type { Model } from "../../types/dto";
import { ModelDownloadProgressCell, ModelResidentSub, ModelRowActions, ModelRowLastTest } from "./ModelRowExtras";
import { modelsStyles } from "./models.stylex";
import { serviceNotice, type ServiceConfirm } from "../../lib/shared-service";

const MODELS_FIT_KEY_BY_INSTALL_KEY = {
  "local-llm.install-dialog.fit.roomy": "local-llm.models.fit.roomy",
  "local-llm.install-dialog.fit.ok": "local-llm.models.fit.fits",
  "local-llm.install-dialog.fit.tight": "local-llm.models.fit.tight",
  "local-llm.install-dialog.fit.over": "local-llm.models.fit.over",
} as const satisfies Record<(typeof FIT_LABEL_KEYS)[keyof typeof FIT_LABEL_KEYS], MessageKey>;

const FIT_LABEL_KEY = Object.fromEntries(
  Object.entries(FIT_LABEL_KEYS).map(([label, key]) => [label, MODELS_FIT_KEY_BY_INSTALL_KEY[key]]),
) as Record<string, MessageKey>;

const FIT_TONE: Record<string, string> = {
  "local-llm.models.fit.roomy": "var(--color-success)",
  "local-llm.models.fit.fits": "var(--color-text-primary)",
  "local-llm.models.fit.tight": "var(--color-warning)",
  "local-llm.models.fit.over": "var(--color-error)",
};

function formatCell(m: Model) {
  const quant = m.quant_bits ? `${m.quant_bits}bit` : m.format?.replace(/^MLX\s+/i, "") || null;
  return [quant, m.running?.engine || m.engine].filter(Boolean).join(" · ") || "—";
}

function ModelThroughputNote({ m, series }: { m: Model; series?: Array<{ ts: number; tok_s: number }> }) {
  const { t, locale } = usePluginMessages();
  if (m.state === "downloading" || m.downloading) {
    return (
      <StackItem xstyle={[modelsStyles.note, modelsStyles.noteHidden] as StyleXStyles}>
        <ModelDownloadProgressCell m={m} />
      </StackItem>
    );
  }
  return (
    <StackItem xstyle={[modelsStyles.note, modelsStyles.noteHidden] as StyleXStyles}>
      {series && series.length >= 2 ? (
        <>
          <StackItem xstyle={modelsStyles.noteBleed}>
            <Sparkline
              values={series.map((p) => p.tok_s)}
              height={26}
              color={m.running ? "var(--color-success)" : "var(--color-text-disabled)"}
              times={series.map((p) =>
                new Date(p.ts * 1000).toLocaleString(locale, {
                  month: "2-digit",
                  day: "2-digit",
                  hour: "2-digit",
                  minute: "2-digit",
                }),
              )}
              fmt={(v) => `${v.toFixed(1)} tok/s`}
            />
          </StackItem>
          <Text
            as="div"
            display="block"
            type="supporting"
            color="secondary"
            hasTruncateTooltip={false}
            textWrap="pretty"
          >
            {t("local-llm.models.row.recent-lead")}{" "}
            <Text type="inherit" color="inherit" weight="bold" xstyle={modelsStyles.num}>
              {series[series.length - 1].tok_s}
            </Text>{" "}
            tok/s
            {" · "}
            {t("local-llm.models.row.recent-tests", { count: series.length })}
          </Text>
        </>
      ) : (
        <>{m.last_test && <ModelRowLastTest test={m.last_test} />}</>
      )}
    </StackItem>
  );
}

function ModelNameCell({ m, onOpen }: { m: Model; onOpen: (sub: "detail" | "chat" | "logs", name: string) => void }) {
  const { t } = usePluginMessages();
  return (
    <StackItem xstyle={modelsStyles.rowMain}>
      <HStack xstyle={modelsStyles.nameRow}>
        <Button
          variant="quiet"
          size="sm"
          xstyle={modelsStyles.nameButton}
          onClick={() => onOpen("detail", m.name)}
          title={t("local-llm.models.title.open-detail")}
          data-testid="models-name"
        >
          <Text weight="bold" color="primary" hasTruncateTooltip={false} xstyle={modelsStyles.nameText}>
            {m.name}
          </Text>
        </Button>
        {m.recommended && (
          <Badge color="var(--color-accent)" soft xstyle={modelsStyles.recommendedBadge}>
            {t("local-llm.models.badge.recommended")}
          </Badge>
        )}
      </HStack>
      <Text
        as="div"
        display="block"
        type="supporting"
        color="disabled"
        maxLines={1}
        hasTruncateTooltip
        xstyle={[modelsStyles.rowSub, modelsStyles.mono] as StyleXStyles}
        title={m.path}
      >
        {m.path_display || m.path}
      </Text>
    </StackItem>
  );
}

function ModelSizeCell({ m }: { m: Model }) {
  const { t } = usePluginMessages();
  const fitKey = m.machine_fit ? FIT_LABEL_KEY[m.machine_fit.label] : undefined;
  return (
    <StackItem xstyle={[modelsStyles.cell, modelsStyles.cellHidden] as StyleXStyles} data-testid="models-size">
      <Text
        as="div"
        display="block"
        type="supporting"
        color="disabled"
        weight="semibold"
        xstyle={modelsStyles.cellLabel}
      >
        {t("local-llm.models.row.size")}
      </Text>
      <Text
        as="div"
        display="block"
        weight="semibold"
        hasTruncateTooltip={false}
        xstyle={[modelsStyles.cellValue, modelsStyles.num] as StyleXStyles}
      >
        {m.size || "—"}
      </Text>
      {m.machine_fit && (
        <Text
          as="div"
          display="block"
          xstyle={[modelsStyles.cellFit, fitKey != null && modelsStyles.fitTone(FIT_TONE[fitKey])] as StyleXStyles}
          title={m.machine_fit.note ?? undefined}
        >
          <Text as="div" display="block" type="supporting" color="inherit" weight="semibold" hasTruncateTooltip={false}>
            {fitKey != null ? t(fitKey) : m.machine_fit.label}
            {m.machine_fit.pct != null && ` · ${m.machine_fit.pct}%`}
          </Text>
        </Text>
      )}
      <ModelResidentSub m={m} />
    </StackItem>
  );
}

function ModelStateCell({
  m,
  op,
  nowMs,
}: {
  m: Model;
  op?: ModelOpEntry | null;
  nowMs: number;
}) {
  const { t } = usePluginMessages();
  const rt = m.running;
  const unsupported = m.runnable === false && !rt;
  const startFailed = isStartFailedState(op, m.state, m.active_operation);
  const effectiveState: DisplayModelState = startFailed
    ? "failed"
    : resolveEffectiveModelState(m.state, m.active_operation, op);
  const isTransition =
    effectiveState === "starting" || effectiveState === "stopping" || effectiveState === "loading";
  const elapsedSec =
    op && isActiveOpPhase(op.phase)
      ? formatElapsedSeconds(op.startedAt, nowMs)
      : m.active_operation?.started_at
        ? formatElapsedSeconds(m.active_operation.started_at * 1000, nowMs)
        : null;
  const label = t(MODEL_STATE_LABEL_KEY[effectiveState]);
  const subText = isTransition
    ? elapsedSec !== null && elapsedSec > 0
      ? `${elapsedSec}s`
      : rt?.port
        ? `:${rt.port}`
        : m.port
          ? `:${m.port}`
          : "—"
    : rt
      ? rt.role === "draft"
        ? t("local-llm.models.row.shared-pid", { pid: rt.pid ?? "?" })
        : [rt.port ? `:${rt.port}` : null, rt.pid ? `pid ${rt.pid}` : null].filter(Boolean).join(" · ") ||
          rt.engine ||
          "—"
      : unsupported
        ? m.unsupported_reason || t("local-llm.models.row.unsupported")
        : m.engines_supported?.join(" / ") || "—";

  return (
    <StackItem xstyle={modelsStyles.state} data-testid="models-state" data-model-state={effectiveState}>
      <Badge color={MODEL_STATE_COLOR[effectiveState]} soft xstyle={modelsStyles.statusBadge}>
        <StatusDot
          variant={MODEL_STATE_DOT[effectiveState]}
          isPulsing={isPulsingModelState(effectiveState)}
          label={label}
        />
        {label}
      </Badge>
      {startFailed && op?.errorMessage ? (
        <Text
          as="div"
          display="block"
          type="supporting"
          color="error"
          maxLines={2}
          hasTruncateTooltip
          title={op.errorMessage}
          xstyle={modelsStyles.errorHint}
          data-testid="models-state-error"
        >
          {op.errorMessage}
        </Text>
      ) : (
        <Text
          as="div"
          display="block"
          type="supporting"
          color={unsupported ? "secondary" : "disabled"}
          hasTruncateTooltip={unsupported}
          maxLines={unsupported ? 2 : undefined}
          title={unsupported ? (m.unsupported_reason ?? undefined) : undefined}
          xstyle={[modelsStyles.rowSub, !unsupported && modelsStyles.mono] as StyleXStyles}
        >
          {subText}
        </Text>
      )}
    </StackItem>
  );
}

/** Single row in the installed models list. */
export function ModelRow({
  m,
  op,
  nowMs,
  series,
  busy,
  confirming,
  onConfirm,
  onCancel,
  onAct,
  onTest,
  onUninstall,
  onOpen,
}: {
  m: Model;
  op?: ModelOpEntry | null;
  nowMs: number;
  series?: Array<{ ts: number; tok_s: number }>;
  busy: boolean;
  confirming: ServiceConfirm | null;
  onConfirm: () => void;
  onCancel: () => void;
  onAct: (
    kind: "start" | "stop",
    config: string,
    name: string,
    acknowledged?: string[],
    options?: { reassignPort?: boolean },
  ) => void;
  onTest: (config: string, name: string) => void;
  onUninstall: () => void;
  onOpen: (sub: "detail" | "chat" | "logs", name: string) => void;
}) {
  const { t } = usePluginMessages();
  const confirmStop = confirming?.kind === "stop";
  const rowBusy = busy || isAnyModelBusy(op, m.state, m.active_operation);
  const startFailed = isStartFailedState(op, m.state, m.active_operation);
  const effectiveState = resolveEffectiveModelState(m.state, m.active_operation, op);
  const notice = confirming
    ? serviceNotice(t, confirming.kind, m.service, confirming.others, {
        port: confirming.port,
        conflictKind: confirming.conflictKind,
      })
    : "";
  return (
    <Grid
      xstyle={
        [
          modelsStyles.row,
          modelsStyles.rowHover,
          modelsStyles.rowBar,
          (Boolean(m.running) || effectiveState === "starting" || effectiveState === "loading") && modelsStyles.rowBarOn,
          effectiveState === "stopping" && modelsStyles.rowBarWarn,
          startFailed && modelsStyles.rowBarError,
          confirming !== null && modelsStyles.rowConfirm,
          modelsStyles.rowNarrow5,
          modelsStyles.rowNarrow3,
          modelsStyles.rowNarrow1,
        ] as StyleXStyles
      }
      data-testid="models-row"
    >
      <ModelNameCell m={m} onOpen={onOpen} />
      <ModelSizeCell m={m} />
      <StackItem xstyle={[modelsStyles.cell, modelsStyles.formatCellHidden] as StyleXStyles}>
        <Text
          as="div"
          display="block"
          type="supporting"
          color="disabled"
          weight="semibold"
          xstyle={modelsStyles.cellLabel}
        >
          {t("local-llm.models.row.format-engine")}
        </Text>
        <Text
          as="div"
          display="block"
          type="body"
          weight="semibold"
          hasTruncateTooltip={false}
          xstyle={modelsStyles.cellValue}
        >
          {formatCell(m)}
        </Text>
      </StackItem>
      <ModelThroughputNote m={m} series={series} />
      <ModelStateCell m={m} op={op} nowMs={nowMs} />
      <HStack xstyle={[modelsStyles.actions, modelsStyles.actionsWide] as StyleXStyles} data-testid="models-actions">
        <ModelRowActions
          m={m}
          op={op}
          busy={rowBusy}
          onConfirm={onConfirm}
          onAct={onAct}
          onTest={onTest}
          onUninstall={onUninstall}
          onOpen={onOpen}
        />
      </HStack>
      {confirming && m.config && confirmStop === Boolean(m.running) && !rowBusy && (
        <HStack xstyle={modelsStyles.confirmBar} data-testid="models-confirm-bar">
          <Text
            type="supporting"
            color="secondary"
            xstyle={modelsStyles.confirmQuestion}
            data-testid="models-confirm-question"
          >
            {[confirmStop ? t("local-llm.models.confirm.question", { name: m.name }) : "", notice]
              .filter(Boolean)
              .join(" ")}
          </Text>
          <HStack xstyle={modelsStyles.confirmActions}>
            <Button
              variant="ghost"
              size="sm"
              xstyle={modelsStyles.actionButton}
              onClick={onCancel}
              data-testid="models-confirm-cancel"
            >
              {t("local-llm.models.action.cancel")}
            </Button>
            {!confirmStop && confirming.canReassignPort && (
              <Button
                variant="secondary"
                size="sm"
                xstyle={modelsStyles.actionButton}
                onClick={() => onAct("start", m.config!, m.name, [], { reassignPort: true })}
                data-testid="models-confirm-reassign-port"
              >
                {t("local-llm.models.action.reassign-port-start")}
              </Button>
            )}
            <Button
              variant="destructive"
              size="sm"
              xstyle={[modelsStyles.actionButton, modelsStyles.dangerTone] as StyleXStyles}
              onClick={() => onAct(confirming.kind, m.config!, m.name, confirming.others)}
              data-testid={confirmStop ? "models-confirm-stop" : "models-confirm-start"}
            >
              {t(
                confirmStop
                  ? "local-llm.models.action.confirm-stop"
                  : confirming.canReassignPort
                    ? "local-llm.models.action.stop-and-start"
                    : "local-llm.models.action.start",
              )}
            </Button>
          </HStack>
        </HStack>
      )}
    </Grid>
  );
}
