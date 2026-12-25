import { useEffect } from "react";
import {
  Badge,
  Banner,
  Button,
  HStack,
  Heading,
  Icon,
  IconButton,
  ListLayout,
  LogHistogram,
  LogLiveToggle,
  LogQueryBar,
  LogViewer,
  SdChevronLeft,
  SegmentedControl,
  SegmentedControlItem,
  Select,
  Skeleton,
  StackItem,
  Text,
  ToggleButton,
  VStack,
  type LogLevel,
  type LogViewerColumns,
  type LogViewerDensity,
} from "@soiadeck/ui-system-ts";
import { useLocale } from "@soiadeck/i18n-ts";
import { usePluginMessages } from "../../i18n";
import { usePlatformSlot } from "../../state/platform-slots";
import { LogsDetailDrawer } from "./LogsDetailDrawer";
import { LogsExportDialog } from "./LogsExportDialog";
import { LogsStatsView } from "./LogsStatsView";
import { LogsLevelBar, LogsSummaryBar } from "./LogsSummaryBar";
import type { LogTimeRange, LogViewMode, TFunction } from "./log-parser";
import { logsStyles } from "./logs.stylex";
import { useLogTail } from "./use-log-tail";

const QUERY_INPUT_SELECTOR = '[data-testid="logs-query-input"]';
const RANGE_KEYS: readonly LogTimeRange[] = ["15m", "1h", "6h", "all"];
const DENSITIES: readonly LogViewerDensity[] = ["table", "compact", "comfortable"];
const TEXT_TARGETS = new Set(["INPUT", "TEXTAREA", "SELECT"]);

const QUICK_SUGGESTIONS = [
  { token: "level:error", descKey: "local-llm.logs.suggest.error" },
  { token: "level:warn,error", descKey: "local-llm.logs.suggest.warn-error" },
  { token: "status:5xx", descKey: "local-llm.logs.suggest.status-5xx" },
  { token: "src:router", descKey: "local-llm.logs.suggest.src-router" },
  { token: "-/health", descKey: "local-llm.logs.suggest.exclude-health" },
] as const;

const RANGE_NAME_KEYS: Record<LogTimeRange, string> = {
  "15m": "local-llm.logs.range.min15",
  "1h": "local-llm.logs.range.hour1",
  "6h": "local-llm.logs.range.hour6",
  all: "local-llm.logs.range.all",
};

type TailState = ReturnType<typeof useLogTail>;

function utcOffsetLabel(): string {
  const hours = -new Date().getTimezoneOffset() / 60;
  return `${hours >= 0 ? "+" : "-"}${Math.abs(hours)}`;
}

function formatMinute(ts: number): string {
  const d = new Date(ts);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function LogsPageHeader({
  model,
  onBack,
  tail,
  t,
}: {
  model?: string;
  onBack: () => void;
  tail: TailState;
  t: TFunction;
}) {
  const { t: platformT } = useLocale();
  return (
    <HStack xstyle={logsStyles.head} data-testid="llm-page-head">
      <StackItem xstyle={logsStyles.headLeft}>
        <Button
          variant="quiet"
          size="sm"
          icon={<Icon icon={SdChevronLeft} size={14} />}
          xstyle={logsStyles.back}
          onClick={onBack}
          data-testid="logs-back"
        >
          {platformT("platform.detail.back")}
        </Button>
        <HStack xstyle={logsStyles.titleRow}>
          <Heading level={1}>{t("local-llm.logs.title")}</Heading>
          {model && (
            <Badge soft xstyle={logsStyles.modelBadge}>
              {model}
            </Badge>
          )}
        </HStack>
        <Text as="div" display="block" type="supporting" color="secondary" xstyle={logsStyles.headMeta}>
          {tail.mine && tail.mine.length > 0
            ? t("local-llm.logs.head.mine-files", { count: tail.mine.length })
            : tail.files.length > 0
              ? t("local-llm.logs.head.whitelist", { count: tail.files.length })
              : t("local-llm.logs.action.reading")}
          {tail.visibleEntries.length > 0 && t("local-llm.logs.head.rows", { count: tail.visibleEntries.length })}
          {tail.counts.err > 0 && t("local-llm.logs.head.errors", { count: tail.counts.err })}
          {tail.counts.warn > 0 && t("local-llm.logs.head.warnings", { count: tail.counts.warn })}
        </Text>
      </StackItem>

      <HStack xstyle={logsStyles.headActs}>
        <SegmentedControl
          variant="log"
          size="sm"
          label={t("local-llm.logs.range.label")}
          value={tail.range}
          onChange={(next) => tail.setRange(next as LogTimeRange)}
          data-testid="logs-range"
        >
          {RANGE_KEYS.map((key) => (
            <SegmentedControlItem key={key} value={key} label={key === "all" ? t("local-llm.logs.range.all") : key} />
          ))}
        </SegmentedControl>

        <SegmentedControl
          variant="log"
          size="sm"
          label={t("local-llm.logs.view.label")}
          value={tail.view}
          onChange={(next) => tail.setView(next as LogViewMode)}
          data-testid="logs-view"
        >
          <SegmentedControlItem value="list" label={t("local-llm.logs.view.list")} />
          <SegmentedControlItem value="stats" label={t("local-llm.logs.view.stats")} />
        </SegmentedControl>

        <LogLiveToggle
          live={tail.follow}
          onLiveChange={tail.setFollow}
          isDisabled={!tail.name}
          data-testid="logs-follow"
        />

        <Button
          size="sm"
          variant="secondary"
          onClick={() => tail.setExportOpen(true)}
          disabled={tail.visibleEntries.length === 0}
          data-testid="logs-download"
        >
          {t("local-llm.logs.action.download")}
        </Button>
        <Button size="sm" variant="secondary" onClick={tail.openInTerminal} disabled={!tail.canOpenInTerminal}>
          {t("local-llm.logs.action.terminal")}
        </Button>
        <Button
          size="sm"
          variant="secondary"
          onClick={() => void tail.load(tail.name, tail.lines, true)}
          disabled={tail.loading}
          data-testid="logs-refresh"
        >
          {tail.loading ? t("local-llm.logs.action.reading") : t("local-llm.logs.action.refresh")}
        </Button>
      </HStack>
    </HStack>
  );
}

function LogsToolsBar({
  model,
  tail,
  matchCounter,
  t,
}: {
  model?: string;
  tail: TailState;
  matchCounter: string;
  t: TFunction;
}) {
  return (
    <HStack xstyle={logsStyles.toolsRow} data-testid="logs-tools">
      <Select
        label={t("local-llm.logs.file.label")}
        isLabelHidden
        size="sm"
        value={tail.name}
        onChange={(next) => tail.setName(next)}
        options={[
          ...(tail.mine && tail.mine.length > 0
            ? [
                {
                  type: "section" as const,
                  title: t("local-llm.logs.file.mine-section", { model: model ?? "" }),
                  options: tail.mine.map((f) => ({ value: f, label: f })),
                },
              ]
            : []),
          {
            type: "section" as const,
            title:
              tail.mine && tail.mine.length > 0
                ? t("local-llm.logs.file.other-section")
                : t("local-llm.logs.file.all-section"),
            options: tail.files.filter((f) => !tail.mine?.includes(f)).map((f) => ({ value: f, label: f })),
          },
        ]}
        xstyle={logsStyles.fileSelect}
        data-testid="logs-file"
      />

      <HStack xstyle={logsStyles.matchGroup} data-testid="logs-match-controls">
        <ToggleButton
          size="sm"
          label={t("local-llm.logs.search.case-sensitive")}
          tooltip={t("local-llm.logs.search.case-sensitive")}
          isPressed={tail.searchOptions.caseSensitive}
          onPressedChange={(pressed) => tail.setSearchOptions((prev) => ({ ...prev, caseSensitive: pressed }))}
          data-testid="logs-match-case"
        >
          Aa
        </ToggleButton>
        <ToggleButton
          size="sm"
          label={t("local-llm.logs.search.whole-word")}
          tooltip={t("local-llm.logs.search.whole-word")}
          isPressed={tail.searchOptions.wholeWord}
          onPressedChange={(pressed) => tail.setSearchOptions((prev) => ({ ...prev, wholeWord: pressed }))}
          data-testid="logs-match-word"
        >
          ab
        </ToggleButton>
        <ToggleButton
          size="sm"
          label={t("local-llm.logs.search.regex")}
          tooltip={t("local-llm.logs.search.regex")}
          isPressed={tail.searchOptions.useRegex}
          onPressedChange={(pressed) => tail.setSearchOptions((prev) => ({ ...prev, useRegex: pressed }))}
          data-testid="logs-match-regex"
        >
          .*
        </ToggleButton>
        {matchCounter && (
          <Text as="span" type="supporting" family="mono" color="secondary" xstyle={logsStyles.matchCount}>
            {matchCounter}
          </Text>
        )}
        <IconButton
          size="sm"
          variant="ghost"
          label={t("local-llm.logs.search.prev-match")}
          tooltip={t("local-llm.logs.search.prev-match")}
          icon={<Icon icon="chevronUp" size="sm" />}
          isDisabled={tail.visibleMatchIds.length === 0}
          onClick={() => tail.jumpMatch(-1)}
          data-testid="logs-match-prev"
        />
        <IconButton
          size="sm"
          variant="ghost"
          label={t("local-llm.logs.search.next-match")}
          tooltip={t("local-llm.logs.search.next-match")}
          icon={<Icon icon="chevronDown" size="sm" />}
          isDisabled={tail.visibleMatchIds.length === 0}
          onClick={() => tail.jumpMatch(1)}
          data-testid="logs-match-next"
        />
      </HStack>

      <HStack xstyle={logsStyles.toolsEnd}>
        <Select
          label={t("local-llm.logs.lines.label")}
          isLabelHidden
          size="sm"
          value={String(tail.lines)}
          onChange={(next) => tail.setLines(Number(next))}
          options={[100, 300, 600, 1000].map((n) => ({
            value: String(n),
            label: t("local-llm.logs.lines.option", { count: n }),
          }))}
          data-testid="logs-lines"
        />
        <Select
          label={t("local-llm.logs.density.label")}
          isLabelHidden
          size="sm"
          value={tail.density}
          onChange={(next) => tail.setDensity(next as LogViewerDensity)}
          options={DENSITIES.map((d) => ({
            value: d,
            label: t(`local-llm.logs.density.${d}` as never),
          }))}
          data-testid="logs-density"
        />
        <Button
          type="button"
          size="sm"
          variant="secondary"
          onClick={() => tail.setNewestFirst((v) => !v)}
          title={
            tail.newestFirst
              ? t("local-llm.logs.action.newest-first-title")
              : t("local-llm.logs.action.oldest-first-title")
          }
          data-testid="logs-order"
        >
          {tail.newestFirst ? t("local-llm.logs.action.newest-first") : t("local-llm.logs.action.oldest-first")}
        </Button>
      </HStack>
    </HStack>
  );
}

function LogsViewerSection({
  model,
  tail,
  initialSkeleton,
  hasFilters,
  columns,
  t,
}: {
  model?: string;
  tail: TailState;
  initialSkeleton: boolean;
  hasFilters: boolean;
  columns: LogViewerColumns;
  t: TFunction;
}) {
  const footer = {
    summary: t("local-llm.logs.footer.rows", { count: tail.visibleEntries.length }),
    writing: tail.follow ? t("local-llm.logs.footer.writing", { count: tail.appendedCount }) : undefined,
    keyHints: [
      { keys: ["/"], label: t("local-llm.logs.footer.key-search") },
      { keys: ["↑", "↓"], label: t("local-llm.logs.footer.key-step") },
      { keys: ["Esc"], label: t("local-llm.logs.footer.key-close") },
    ],
  };

  const emptyConfig = hasFilters
    ? {
        title: t("local-llm.logs.box.no-match"),
        description: t("local-llm.logs.empty.filtered-desc"),
        action: (
          <Button size="sm" variant="secondary" onClick={tail.resetFilters} data-testid="logs-clear-filters">
            {t("local-llm.logs.action.clear-filters")}
          </Button>
        ),
      }
    : {
        title: t("local-llm.logs.box.empty-file"),
        description: t("local-llm.logs.empty.none-desc"),
      };

  const detailNode =
    tail.selectedEntry !== null ? (
      <LogsDetailDrawer
        entry={tail.selectedEntry}
        allEntries={tail.allEntries}
        fileName={tail.name}
        model={model}
        siblingIndex={tail.siblingIndex}
        sameLevelCount={tail.sameLevelCount}
        aroundOpen={tail.aroundOpen}
        onToggleAround={() => tail.setAroundOpen((v) => !v)}
        onSelectSibling={tail.selectSibling}
        onSelectEntry={(id) => tail.selectEntry(id)}
        onFilterPattern={(pid) => {
          tail.setQ(`pattern:${pid}`);
          tail.setHiddenLevels([]);
          tail.setView("list");
          tail.setTip(t("local-llm.logs.tip.pattern-filtered"));
        }}
        onFilterToken={(val) => tail.addToken(val)}
        onFeedback={tail.setTip}
        onClose={() => tail.selectEntry(null)}
        t={t}
      />
    ) : undefined;

  return (
    <ListLayout
      xstyle={logsStyles.mainLayout}
      detailWidth={420}
      overlayBreakpoint={1200}
      detailOpen={detailNode !== undefined}
      onDetailClose={() => tail.selectEntry(null)}
      detail={detailNode}
      data-testid="list-layout-llm-logs"
    >
      <StackItem xstyle={logsStyles.viewerCol} data-testid="logs-wrap">
        {initialSkeleton ? (
          <VStack xstyle={logsStyles.skeletonBox} data-testid="logs-box">
            {Array.from({ length: 12 }, (_, i) => (
              <Skeleton key={i} w={`${50 + ((i * 37) % 45)}%`} h={14} xstyle={logsStyles.skeletonRow} />
            ))}
          </VStack>
        ) : (
          <LogViewer
            lines={tail.logLines}
            follow={tail.follow && !tail.newestFirst}
            onFollowChange={tail.setFollow}
            wrap={tail.wrap}
            onWrapChange={tail.setWrap}
            density={tail.density}
            levelStyle="code"
            emphasis={{ highlight: tail.highlightTerms, statusColors: true, dimMilliseconds: true }}
            keepPositionOnPrepend={!tail.follow && tail.newestFirst}
            revealSelected={!tail.follow}
            selectedId={tail.selectedId}
            onSelect={(line) => tail.selectEntry(tail.selectedId === Number(line.id) ? null : Number(line.id))}
            onCopy={(_payload, ok) =>
              tail.setTip(ok ? t("local-llm.logs.tip.copied") : t("local-llm.logs.tip.copy-failed", { path: "-" }))
            }
            onClear={tail.clearView}
            labels={{
              list: t("local-llm.logs.title"),
              columns,
              levels: {
                critical: t("local-llm.logs.level.err"),
                error: t("local-llm.logs.level.err"),
                warn: t("local-llm.logs.level.warn"),
                info: t("local-llm.logs.level.info"),
                debug: t("local-llm.logs.level.debug"),
              },
            }}
            emptyLabel={hasFilters ? t("local-llm.logs.box.no-match") : t("local-llm.logs.box.empty-file")}
            empty={emptyConfig}
            footer={footer}
            xstyle={logsStyles.viewerFill}
            data-testid="logs-box"
          />
        )}
      </StackItem>
    </ListLayout>
  );
}

export function Logs({ model, onBack }: { model?: string; onBack: () => void }) {
  const { t, locale } = usePluginMessages();
  const status = usePlatformSlot("machine", { live: false });
  const tail = useLogTail(model, t);
  const { view, visibleEntries, selectedId, selectEntry } = tail;

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      const inInput = Boolean(target && (target.isContentEditable || TEXT_TARGETS.has(target.tagName)));
      if (event.key === "/" && !inInput) {
        const input = document.querySelector<HTMLInputElement>(QUERY_INPUT_SELECTOR);
        if (!input) return;
        event.preventDefault();
        input.focus();
      } else if (event.key === "Escape" && !inInput) {
        selectEntry(null);
      } else if ((event.key === "ArrowDown" || event.key === "j") && !inInput && view === "list") {
        if (visibleEntries.length === 0) return;
        event.preventDefault();
        const idx = visibleEntries.findIndex((e) => e.id === selectedId);
        const next = visibleEntries[Math.min(visibleEntries.length - 1, idx + 1)];
        if (next) selectEntry(next.id);
      } else if ((event.key === "ArrowUp" || event.key === "k") && !inInput && view === "list") {
        if (visibleEntries.length === 0) return;
        event.preventDefault();
        const idx = visibleEntries.findIndex((e) => e.id === selectedId);
        const prev = visibleEntries[Math.max(0, idx - 1)];
        if (prev) selectEntry(prev.id);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [view, visibleEntries, selectedId, selectEntry]);

  const initialSkeleton = tail.loading && !tail.content && !tail.err;
  const hasFilters = tail.q.trim() !== "" || tail.brush !== null || tail.hiddenLevels.length > 0;
  const suggestions = QUICK_SUGGESTIONS.filter((item) => !tail.q.split(/\s+/).includes(item.token)).map((item) => ({
    token: item.token,
    description: t(item.descKey),
  }));

  const columns: LogViewerColumns = {
    time: t("local-llm.logs.columns.time", { offset: utcOffsetLabel() }),
    level: t("local-llm.logs.columns.level"),
    source: t("local-llm.logs.columns.source"),
    hosts: t("local-llm.logs.columns.file"),
    message: t("local-llm.logs.columns.message"),
  };

  const rangeLabel = tail.brush
    ? `${formatMinute(tail.brush.start)}–${formatMinute(tail.brush.end)}`
    : t(RANGE_NAME_KEYS[tail.range] as never);

  const histogramTotals: Record<LogLevel, number> = {
    critical: 0,
    error: tail.counts.err,
    warn: tail.counts.warn,
    info: tail.counts.info + tail.counts.plain,
    debug: tail.counts.debug,
  };

  const matchCounter =
    tail.visibleMatchIds.length > 0
      ? `${tail.activeMatchIdx + 1} / ${tail.visibleMatchIds.length}`
      : tail.q.trim()
        ? "0 / 0"
        : "";

  return (
    <VStack xstyle={logsStyles.root} data-testid="logs-page">
      <LogsPageHeader model={model} onBack={onBack} tail={tail} t={t} />

      <StackItem xstyle={logsStyles.queryWrap}>
        <LogQueryBar
          value={tail.q}
          onValueChange={tail.setQ}
          livePlacement="external"
          suggestions={suggestions}
          onSuggestionSelect={tail.addToken}
          error={tail.regexError ?? undefined}
          labels={{ placeholder: t("local-llm.logs.search.label") }}
          data-testid="logs-query"
        />
      </StackItem>

      <LogsToolsBar model={model} tail={tail} matchCounter={matchCounter} t={t} />

      <LogsLevelBar
        hiddenLevels={tail.hiddenLevels}
        onToggleLevel={tail.toggleLevel}
        onResetLevels={() => tail.setHiddenLevels([])}
        totalCount={tail.matchedEntries.length}
        counts={tail.counts}
        t={t}
      />

      {tail.tip && (
        <Banner
          tier="note"
          status="info"
          title={tail.tip}
          isDismissable
          onDismiss={() => tail.setTip(null)}
          data-testid="logs-tip"
        />
      )}

      {tail.err && (
        <Banner
          tier="note"
          status="error"
          title={tail.err}
          endContent={
            <Button size="sm" variant="primary" onClick={() => void tail.load(tail.name, tail.lines, true)}>
              {t("local-llm.logs.action.retry")}
            </Button>
          }
          data-testid="logs-error-banner"
        />
      )}

      <LogHistogram
        buckets={tail.histogramBuckets}
        selection={tail.brush}
        onSelectionChange={tail.setBrush}
        barShape="prototype"
        hiddenLevels={tail.hiddenLevels}
        onLevelToggle={tail.toggleLevel}
        totals={histogramTotals}
        labels={{ activity: t("local-llm.logs.histogram.activity", { count: tail.matchedEntries.length }) }}
        rangeLabel={rangeLabel}
        formatTime={formatMinute}
        isLoading={initialSkeleton}
        xstyle={logsStyles.histogramSpacing}
        data-testid="logs-histogram"
      />

      {tail.view === "stats" ? (
        <LogsStatsView
          kpis={tail.kpis}
          patterns={tail.patterns}
          totalVisible={tail.visibleEntries.length}
          onSelectPattern={(pid) => {
            tail.setQ(`pattern:${pid}`);
            tail.setView("list");
          }}
          t={t}
        />
      ) : (
        <LogsViewerSection
          model={model}
          tail={tail}
          initialSkeleton={initialSkeleton}
          hasFilters={hasFilters}
          columns={columns}
          t={t}
        />
      )}

      <LogsSummaryBar
        name={tail.name}
        path={tail.path}
        meta={tail.meta}
        lines={tail.lines}
        searchedCount={tail.matchedEntries.length}
        readBytes={tail.readBytes}
        firstTs={tail.firstTs}
        locale={locale}
        counts={tail.counts}
        sess={tail.sess}
        onCopyFailed={tail.copyPathFailed}
        t={t}
      />

      {status.error && (
        <Text as="div" display="block" type="supporting" color="disabled" xstyle={logsStyles.note}>
          {t("local-llm.logs.machine-down")}
        </Text>
      )}

      <LogsExportDialog
        isOpen={tail.exportOpen}
        fileName={tail.name}
        rowCount={tail.visibleEntries.length}
        onOpenChange={tail.setExportOpen}
        onConfirm={tail.confirmExport}
        t={t}
      />
    </VStack>
  );
}
