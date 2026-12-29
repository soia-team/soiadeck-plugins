import type { StyleXStyles } from "@stylexjs/stylex";
import { type ReactNode, useState } from "react";
import { useErrorCode } from "@soiadeck/error-view-ts";
import { retryModels, useModelsSlot } from "../../state/store";
import { usePlatformSlot } from "../../state/platform-slots";
import {
  Button,
  ErrorCode,
  FilterChip,
  Grid,
  HStack,
  ListLayout,
  PageHeader,
  SdFolder,
  SdRefresh,
  Skeleton,
  Spinner,
  StackItem,
  Tabs,
  Text,
  TextInput,
  VStack,
} from "@soiadeck/ui-system-ts";
import { llmTabsRow } from "../../components/llm-navigation";
import { useLlmPageTabs } from "../../hooks/use-llm-navigation";
import { ManageDirDialog } from "../../components/ManageDirDialog";
import { SlowLoadingBanner, useSlowLoading } from "../../components/SlowLoadingBanner";
import { UninstallDialog } from "../../components/UninstallDialog";
import { ModelsSummaryCards } from "./ModelsSummaryCards";
import { ModelsActionMessage, ModelsEmptySection, modelToUninstallLocal } from "./ModelRowExtras";
import { ModelRow } from "./ModelRow";
import type { Model } from "../../types/dto";
import type { PluginDetailListState } from "@soiadeck/plugin-api-ts";
import { modelsStyles } from "./models.stylex";
import { usePluginMessages } from "../../i18n";
import { useModelsActions } from "./useModelsActions";
import { type ModelsFilter, useModelsListState } from "./useModelsListState";
import { useLocale } from "@soiadeck/i18n-ts";
import { localizeSentences } from "../../lib/sentence";

const EMPTY_MODELS: Model[] = [];

function ModelsSkeletonRows() {
  return (
    <>
      {[0, 1, 2, 3].map((i) => (
        <Grid xstyle={modelsStyles.row} key={i} data-testid="models-row">
          <StackItem xstyle={modelsStyles.rowMain}>
            <Skeleton w={230} h={16} />
            <Skeleton w="100%" h={12} xstyle={modelsStyles.skeletonOffset} />
          </StackItem>
          <StackItem xstyle={[modelsStyles.cell, modelsStyles.cellHidden] as StyleXStyles}>
            <Skeleton w={54} h={14} xstyle={modelsStyles.skeletonOffsetTall} />
          </StackItem>
          <StackItem xstyle={[modelsStyles.cell, modelsStyles.formatCellHidden] as StyleXStyles}>
            <Skeleton w={92} h={14} xstyle={modelsStyles.skeletonOffsetTall} />
          </StackItem>
          <StackItem xstyle={[modelsStyles.note, modelsStyles.noteHidden] as StyleXStyles}>
            <Skeleton w="70%" h={12} />
          </StackItem>
          <StackItem xstyle={modelsStyles.state}>
            <Skeleton w={78} h={22} r={999} />
          </StackItem>
          <HStack xstyle={[modelsStyles.actions, modelsStyles.actionsWide] as StyleXStyles}>
            <Skeleton w={140} h={26} r={8} />
          </HStack>
        </Grid>
      ))}
    </>
  );
}

function ModelsHeader({
  loading,
  allowRescan,
  totalCount,
  runningCount,
  memUsedGb,
  stateAgeSeconds,
  refreshedAt,
  rescanning,
  onRescan,
  onOpenManageDir,
}: {
  loading: boolean;
  allowRescan: boolean;
  totalCount: number;
  runningCount: number;
  memUsedGb?: number | null;
  stateAgeSeconds?: number | null;
  refreshedAt?: number | null;
  rescanning: boolean;
  onRescan: () => void;
  onOpenManageDir: () => void;
}) {
  const { t } = usePluginMessages();
  const { formatTime } = useLocale();
  const modelCount = t("local-llm.models.summary.models", { count: totalCount });
  let facts: ReactNode[];
  if (loading) {
    facts = [<Skeleton key="loading" w={260} h={13} />];
  } else if (totalCount === 0) {
    facts = [modelCount];
  } else {
    facts = [modelCount, t("local-llm.models.summary.running", { count: runningCount })];
    if (memUsedGb != null) {
      facts.push(t("local-llm.models.summary.memory", { size: memUsedGb.toFixed(1) }));
    }
    if (stateAgeSeconds != null) {
      facts.push(t("local-llm.models.summary.state-age", { seconds: stateAgeSeconds }));
    }
  }
  if (!loading && refreshedAt != null) {
    facts.push(t("local-llm.models.summary.refreshed-at", { time: formatTime(refreshedAt) }));
  }
  return (
    <StackItem xstyle={modelsStyles.head}>
      <PageHeader
        dashboard
        leadInk="title"
        title={t("local-llm.models.title")}
        facts={facts}
        actions={
          <>
            <Button
              variant="secondary"
              size="sm"
              leading={<SdFolder size={18} aria-hidden="true" />}
              onClick={onOpenManageDir}
              title={t("local-llm.models.action.manage-dir-title")}
              data-testid="models-manage-dir"
            >
              {t("local-llm.models.action.manage-dir")}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              leading={
                rescanning ? <Spinner size="sm" aria-hidden="true" /> : <SdRefresh size={18} aria-hidden="true" />
              }
              onClick={onRescan}
              disabled={rescanning || !allowRescan}
              aria-busy={rescanning}
              title={t("local-llm.models.action.rescan-title")}
              data-testid="models-rescan"
            >
              {rescanning ? t("local-llm.models.action.rescanning") : t("local-llm.models.action.rescan")}
            </Button>
          </>
        }
        data-testid="models-head"
      />
    </StackItem>
  );
}

function ModelsFilterBar({
  totalCount,
  runningCount,
  draftCount,
  engines,
  filter,
  onFilterChange,
  query,
  onQueryChange,
}: {
  totalCount: number;
  runningCount: number;
  draftCount: number;
  engines: readonly string[];
  filter: ModelsFilter;
  onFilterChange: (next: ModelsFilter) => void;
  query: string;
  onQueryChange: (next: string) => void;
}) {
  const { t } = usePluginMessages();
  const chips: Array<[ModelsFilter, string]> = [
    ["all", t("local-llm.models.filter.all", { count: totalCount })],
    ["running", t("local-llm.models.filter.running", { count: runningCount })],
    ["idle", t("local-llm.models.filter.idle", { count: totalCount - runningCount })],
    ...(draftCount
      ? [["draft", t("local-llm.models.filter.draft", { count: draftCount })] as [ModelsFilter, string]]
      : []),
    ...engines.map((e) => [`engine:${e}`, e] as [ModelsFilter, string]),
  ];
  return (
    <HStack xstyle={modelsStyles.filters} data-testid="models-filters">
      <HStack xstyle={modelsStyles.chipRow}>
        {chips.map(([id, label]) => (
          <FilterChip key={id} selected={filter === id} onClick={() => onFilterChange(id)}>
            {label}
          </FilterChip>
        ))}
      </HStack>
      <HStack xstyle={modelsStyles.searchField}>
        <TextInput
          label={t("local-llm.models.search.label")}
          hasClear
          width="100%"
          value={query}
          placeholder={t("local-llm.models.search.label")}
          onChange={(e) => onQueryChange(e.target.value)}
          data-testid="models-search"
        />
      </HStack>
    </HStack>
  );
}

function ModelsListErrorBanner({
  error,
  retryLabel,
  onRetry,
}: {
  error: unknown;
  retryLabel: string;
  onRetry: () => void;
}) {
  const errorProps = useErrorCode(error, onRetry);
  return (
    <ErrorCode
      {...errorProps}
      action={
        <Button size="sm" variant="primary" onClick={onRetry} data-testid="models-error-retry">
          {retryLabel}
        </Button>
      }
      data-testid="models-error-banner"
    />
  );
}

export function Models({
  onOpen,
  restoreState,
  pickDirectory = null,
}: {
  onOpen: (sub: "detail" | "chat" | "logs", name: string, listState?: PluginDetailListState) => void;
  restoreState?: PluginDetailListState;
  pickDirectory?: (() => Promise<string | null>) | null;
}) {
  const { t } = usePluginMessages();
  const pageTabs = useLlmPageTabs("installed", t);
  const slot = useModelsSlot();
  const replies = localizeSentences(slot.data, t);
  const machine = usePlatformSlot("machine");
  const all = replies?.models ?? EMPTY_MODELS;
  const hasModels = all.length > 0;
  const initialLoading = slot.loading && !hasModels;
  const slowLoading = useSlowLoading(initialLoading);
  const listError = slot.error ? (slot.errorCause ?? slot.error) : null;
  const [manageDirOpen, setManageDirOpen] = useState(false);

  const { q, setQ, filter, setFilter, pageRef, tok, list, runningCount, draftCount, engines, openPage, clearFilter } =
    useModelsListState({ all, restoreState, onOpen });
  const {
    operations,
    nowMs,
    confirming,
    setConfirming,
    askStop,
    uninstallTarget,
    setUninstallTarget,
    uninstalling,
    msg,
    setMsg,
    rescanning,
    refreshedAt,
    rescan,
    test,
    act,
    retryAction,
    doUninstall,
  } = useModelsActions(all);

  return (
    <StackItem ref={pageRef} data-testid="models-page">
      <ModelsHeader
        loading={initialLoading}
        allowRescan={!initialLoading || slowLoading}
        totalCount={all.length}
        runningCount={runningCount}
        memUsedGb={machine.data?.mem_used_gb}
        stateAgeSeconds={replies?.state_age_seconds}
        refreshedAt={refreshedAt}
        rescanning={rescanning}
        onRescan={rescan}
        onOpenManageDir={() => setManageDirOpen(true)}
      />

      <StackItem xstyle={pageTabs ? llmTabsRow : undefined} data-testid="llm-tabs">
        {pageTabs && <Tabs {...pageTabs} />}
      </StackItem>

      {hasModels && (
        <ModelsSummaryCards models={all} operations={operations} response={replies} machine={machine.data} />
      )}

      {listError !== null && !hasModels && (
        <ModelsListErrorBanner
          error={listError}
          retryLabel={t("local-llm.models.action.retry")}
          onRetry={() => void retryModels()}
        />
      )}

      <SlowLoadingBanner
        loading={initialLoading}
        onRetry={() => void retryModels()}
        testId="models-slow-banner"
      />

      {hasModels && (
        <ModelsFilterBar
          totalCount={all.length}
          runningCount={runningCount}
          draftCount={draftCount}
          engines={engines}
          filter={filter}
          onFilterChange={setFilter}
          query={q}
          onQueryChange={setQ}
        />
      )}

      <ModelsActionMessage
        msg={msg}
        onClear={() => setMsg(null)}
        onOpenLogs={(name) => openPage("logs", name)}
        onRetry={retryAction}
      />

      <ListLayout data-testid="list-layout-llm-installed">
        <VStack xstyle={modelsStyles.list} data-testid="models-list">
          {!initialLoading && list.length > 0 && (
            <Grid xstyle={modelsStyles.headerRow} role="row" data-testid="models-table-header">
              <Text type="supporting" weight="medium" color="secondary" xstyle={modelsStyles.headerCol}>
                {t("local-llm.models.col.model")}
              </Text>
              <Text type="supporting" weight="medium" color="secondary" xstyle={modelsStyles.headerCol}>
                {t("local-llm.models.col.size")}
              </Text>
              <Text type="supporting" weight="medium" color="secondary" xstyle={modelsStyles.headerCol}>
                {t("local-llm.models.col.format-engine")}
              </Text>
              <Text type="supporting" weight="medium" color="secondary" xstyle={modelsStyles.headerCol}>
                {t("local-llm.models.col.throughput-usage")}
              </Text>
              <Text type="supporting" weight="medium" color="secondary" xstyle={modelsStyles.headerCol}>
                {t("local-llm.models.col.state")}
              </Text>
              <StackItem />
            </Grid>
          )}
          {initialLoading ? (
            <ModelsSkeletonRows />
          ) : list.length === 0 ? (
            <ModelsEmptySection
              hasAny={all.length > 0}
              hasError={Boolean(slot.error)}
              onOpenManageDir={() => setManageDirOpen(true)}
              onClearFilter={clearFilter}
            />
          ) : (
            list.map((m) => (
              <ModelRow
                key={m.name}
                m={m}
                op={m.config ? (operations[m.config] ?? null) : null}
                nowMs={nowMs}
                series={tok[m.name]}
                busy={false}
                confirming={confirming?.name === m.name ? confirming : null}
                onConfirm={() => askStop(m)}
                onCancel={() => setConfirming(null)}
                onAct={act}
                onTest={test}
                onUninstall={() => setUninstallTarget(m)}
                onOpen={openPage}
              />
            ))
          )}
        </VStack>
      </ListLayout>

      {manageDirOpen && <ManageDirDialog onClose={() => setManageDirOpen(false)} pickDirectory={pickDirectory} />}
      {uninstallTarget && (
        <UninstallDialog
          local={modelToUninstallLocal(uninstallTarget)}
          busy={uninstalling}
          onCancel={() => {
            if (!uninstalling) setUninstallTarget(null);
          }}
          onConfirm={doUninstall}
        />
      )}
    </StackItem>
  );
}
