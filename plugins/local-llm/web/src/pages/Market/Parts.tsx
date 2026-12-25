import {
  Badge,
  Button,
  HStack,
  ProgressBar,
  SdCheck,
  SdDownload,
  SdKey,
  StackItem,
  Text,
  Tooltip,
  VStack,
  formatBytes,
  formatDuration,
  type BadgeProps,
} from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import type { MarketFit, MarketFitPoint, MarketSource, MarketTask } from "../../types/dto";
import {
  FIT_LABEL_KEY,
  FIT_TONE,
  type FitTone,
  type MarketModelWithAccess,
  fmtCtx,
  noInstallReason,
  noInstallText,
  pointAt,
} from "./model";
import { marketStyles as s } from "./market.stylex";

export const FIT_BADGE_VARIANT: Record<FitTone, NonNullable<BadgeProps["variant"]>> = {
  ok: "green",
  fine: "cyan",
  tight: "orange",
  over: "red",
};

export function fitBadgeVariant(label: string | null | undefined): NonNullable<BadgeProps["variant"]> {
  if (!label) return "neutral";
  const tone = FIT_TONE[label];
  return tone ? FIT_BADGE_VARIANT[tone] : "neutral";
}

export function Pager({
  page,
  hasMore,
  sources,
  limit,
  busy,
  onGo,
}: {
  page: number;
  hasMore: boolean;
  sources: MarketSource[];
  limit: number;
  busy: boolean;
  onGo: (p: number) => void;
}) {
  const { t } = usePluginMessages();
  const only = sources.length === 1 ? sources[0] : null;
  const pages = only && typeof only.total === "number" ? Math.max(1, Math.ceil(only.total / limit)) : null;
  const totalPages = pages == null ? undefined : hasMore ? pages : Math.min(pages, page);

  return (
    <HStack
      divider="top"
      justify="center"
      vAlign="center"
      gap={3}
      xstyle={s.pager}
      role="navigation"
      aria-label={t("local-llm.market.pager.nav")}
      data-testid="market-pager"
    >
      <Button size="sm" variant="ghost" disabled={page <= 1 || busy} onClick={() => onGo(page - 1)}>
        {t("local-llm.market.pager.prev")}
      </Button>
      <Text type="supporting" color="secondary" hasTabularNumbers>
        {totalPages != null
          ? t("local-llm.market.pager.page-of", { page, total: totalPages })
          : t("local-llm.market.head.page", { page })}
      </Text>
      <Button size="sm" variant="secondary" disabled={!hasMore || busy} onClick={() => onGo(page + 1)}>
        {t("local-llm.market.pager.next")}
      </Button>
    </HStack>
  );
}

export function FitBadge({ fit, curve, ctx }: { fit: MarketFit | null; curve: MarketFitPoint[] | null; ctx: number }) {
  const { t, locale } = usePluginMessages();
  const p = curve && curve.length ? pointAt(curve, ctx) : null;
  const label = p?.fit ?? fit?.label ?? null;
  const pct = p ? p.pct : (fit?.pct ?? null);

  if (label == null) {
    return (
      <VStack xstyle={s.badgeLine}>
        <Badge tier="chip" variant="neutral">
          {t("local-llm.market.fit.unestimable")}
        </Badge>
        <Text type="supporting" color="secondary">
          {t("local-llm.market.row.size-unknown")}
        </Text>
      </VStack>
    );
  }

  const fitText = FIT_LABEL_KEY[label] ? t(FIT_LABEL_KEY[label]) : label;
  const need = p
    ? p.need_human || (p.need_bytes ? formatBytes(p.need_bytes, { locale, style: "compact" }) : null)
    : fit?.need_human || (fit?.need_bytes ? formatBytes(fit.need_bytes, { locale, style: "compact" }) : null);
  const title = p
    ? t("local-llm.market.fit-badge.title", {
        ctx: fmtCtx(p.ctx),
        need: need ?? t("local-llm.market.unknown"),
        pct: pct == null ? t("local-llm.market.unknown") : `${pct}%`,
      }) +
      (p.ctx < ctx
        ? t("local-llm.market.fit-badge.title-short", { model_ctx: fmtCtx(p.ctx), selected: fmtCtx(ctx) })
        : "")
    : (fit?.note ?? undefined);

  const badgeLabel = p ? `${fitText} · ${fmtCtx(p.ctx)}` : `${fitText}${pct == null ? "" : ` · ${pct}%`}`;

  return (
    <VStack xstyle={s.badgeLine}>
      <Tooltip content={title}>
        <StackItem>
          <Badge tier="chip" variant={fitBadgeVariant(label)}>
            {badgeLabel}
          </Badge>
        </StackItem>
      </Tooltip>
      <Text type="supporting" color="secondary">
        {need
          ? t("local-llm.market.fit-badge.need", { need })
          : p
            ? t("local-llm.market.fit-badge.ctx", { ctx: fmtCtx(p.ctx) })
            : t("local-llm.market.fit-badge.size-only")}
      </Text>
    </VStack>
  );
}

export function TaskCell({
  m,
  t: task,
  fitLabel,
  onInstall,
  onRetry,
  onCancel,
  onUninstall,
}: {
  m: MarketModelWithAccess;
  t: MarketTask | undefined;
  fitLabel: string | null;
  onInstall: () => void;
  onRetry: (t: MarketTask) => void;
  onCancel: (t: MarketTask) => void;
  onUninstall: () => void;
}) {
  const { t, locale } = usePluginMessages();
  const active = task && (task.state === "downloading" || task.state === "verifying");

  if (active && task) {
    const pct = task.bytes_total ? Math.min(100, (task.bytes_done / task.bytes_total) * 100) : null;
    const verifying = task.state === "verifying";
    const meta = verifying
      ? task.files_total > 0
        ? t("local-llm.market.task.verifying-files", { count: task.files_total })
        : t("local-llm.market.task.verifying")
      : [
          t("local-llm.market.task.downloaded-short", {
            done: formatBytes(task.bytes_done, { locale, style: "compact" }),
          }),
          task.eta_seconds != null
            ? t("local-llm.market.task.remaining", { eta: formatDuration(task.eta_seconds, { locale }) })
            : null,
        ]
          .filter(Boolean)
          .join(" · ");

    return (
      <VStack xstyle={s.prog}>
        <HStack xstyle={s.progHead}>
          <Text as="span" type="supporting" weight="semibold" color="accent" flexNone hasTabularNumbers>
            {verifying
              ? t("local-llm.market.task.verifying-short")
              : pct == null
                ? t("local-llm.market.task.size-unknown")
                : `${pct.toFixed(0)}%`}
          </Text>
          <Text as="span" type="supporting" color="secondary" xstyle={s.progMeta}>
            {meta}
          </Text>
          {!verifying && (
            <Button variant="link" size="back" xstyle={s.progCancel} onClick={() => onCancel(task)}>
              {t("local-llm.market.task.cancel")}
            </Button>
          )}
        </HStack>
        <Tooltip content={`${task.downloader} · ${task.target}`}>
          <StackItem>
            <ProgressBar
              label={t("local-llm.market.task.progress-label", { name: m.name })}
              isLabelHidden
              size="thin"
              fillTone={verifying ? "cyan" : "accent"}
              value={pct ?? 0}
              max={100}
              isIndeterminate={pct == null}
            />
          </StackItem>
        </Tooltip>
      </VStack>
    );
  }

  if (task && task.state === "failed") {
    const partial = task.files_done > 0 && task.files_total > 0 && task.files_done < task.files_total;
    return (
      <>
        <Badge tier="chip" variant={partial ? "orange" : "red"}>
          {partial
            ? t("local-llm.market.task.partial", { done: task.files_done, total: task.files_total })
            : t("local-llm.market.task.failed")}
        </Badge>
        <Button
          size="sm"
          variant="secondary"
          onClick={() => onRetry(task)}
          title={t("local-llm.market.task.retry-title")}
        >
          {partial ? t("local-llm.market.task.retry-missing") : t("local-llm.market.task.retry")}
        </Button>
      </>
    );
  }

  if (task && task.state === "cancelled") {
    return (
      <>
        <Badge tier="chip" variant="neutral">
          {t("local-llm.market.task.cancelled")}
        </Badge>
        <Button
          size="sm"
          variant="secondary"
          onClick={() => onRetry(task)}
          title={t("local-llm.market.task.retry-title")}
        >
          {t("local-llm.market.task.reinstall")}
        </Button>
      </>
    );
  }

  if (m.installed || task?.state === "done") {
    return (
      <>
        <Badge tier="chip" variant="green">
          <HStack gap={1} vAlign="center">
            <SdCheck size={12} aria-hidden="true" />
            {t("local-llm.market.row.installed")}
          </HStack>
        </Badge>
        <Button size="sm" variant="ghost" onClick={onUninstall} title={t("local-llm.market.task.uninstall-title")}>
          {t("local-llm.market.task.uninstall")}
        </Button>
      </>
    );
  }

  const blockReason = noInstallReason(m);
  const blockText = noInstallText(blockReason, t);
  if (blockText) {
    return (
      <Tooltip content={blockText}>
        <StackItem data-testid="market-row-no-install" data-no-install-reason={blockText}>
          <Badge tier="chip" variant="neutral">
            <HStack gap={1} vAlign="center">
              <SdKey size={12} aria-hidden="true" />
              {t("local-llm.market.task.cannot-install")}
            </HStack>
          </Badge>
        </StackItem>
      </Tooltip>
    );
  }

  const isOver = fitLabel ? FIT_TONE[fitLabel] === "over" : false;
  return (
    <Button
      size="sm"
      variant={isOver ? "secondary" : "primary"}
      leading={<SdDownload size={14} />}
      onClick={onInstall}
      title={t("local-llm.market.task.install-title", { id: m.id })}
    >
      {t("local-llm.market.task.install")}
    </Button>
  );
}
