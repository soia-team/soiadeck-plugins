import { useRef } from "react";
import { useErrorCode } from "@soiadeck/error-view-ts";
import {
  Button,
  Card,
  EmptyState,
  ErrorCode,
  HStack,
  ListLayout,
  SdMarket,
  Stack,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import { InstallDialog } from "../../components/InstallDialog";
import { SlowLoadingBanner } from "../../components/SlowLoadingBanner";
import { UninstallDialog } from "../../components/UninstallDialog";
import { MarketFilters } from "./MarketFilters";
import { MarketHeader } from "./MarketHeader";
import { MarketListSkeleton, MarketModelRow, MarketTableHeader } from "./MarketModelRow";
import { MarketStatusBanners } from "./MarketStatusBanners";
import { Pager } from "./Parts";
import { marketStyles as s } from "./market.stylex";
import { PAGE_SIZE } from "./model";
import { useMarket } from "./use-market";

function MarketErrorNotice({ error, onRetry, title }: { error: unknown; onRetry: () => void; title: string }) {
  const errorProps = useErrorCode(error, onRetry);
  return <ErrorCode {...errorProps} title={title} />;
}

/**
 * Model market page: read-only HuggingFace / ModelScope proxy list served via local backend.
 */
export function Market() {
  const pageRef = useRef<HTMLDivElement | null>(null);
  const listTop = useRef<HTMLDivElement | null>(null);
  const vm = useMarket(pageRef, listTop);

  return (
    <VStack ref={pageRef} gap={4} xstyle={s.page} data-testid="llm-market-page">
      <MarketHeader
        headFacts={vm.headFacts}
        q={vm.q}
        setQ={vm.setQ}
        mach={vm.mach}
        machErr={vm.machErr}
        pageTabs={vm.pageTabs}
        t={vm.t}
      />

      <MarketFilters
        ctxChips={vm.ctxChips}
        ctx={vm.ctx}
        setCtx={vm.setCtx}
        fits={vm.fits}
        fitLabel={vm.fitLabel}
        src={vm.src}
        setSrc={vm.setSrc}
        fmt={vm.fmt}
        setFmt={vm.setFmt}
        taskOpts={vm.taskOpts}
        shownTasks={vm.shownTasks}
        tasks={vm.selectedTasks}
        toggleTask={vm.toggleTask}
        hiddenTaskCount={vm.hiddenTaskCount}
        taskMore={vm.taskMore}
        toggleTaskMore={vm.toggleTaskMore}
        quants={vm.quants}
        toggleQuant={vm.toggleQuant}
        mach={vm.mach}
        toggleFit={vm.toggleFit}
        sort={vm.sort}
        setSort={vm.setSort}
        activeFilters={vm.activeFilters}
        clearFilters={vm.clearFilters}
        t={vm.t}
      />

      <MarketStatusBanners
        upstreamMsg={vm.upstreamMsg}
        installMsg={vm.installMsg}
        onDismissInstallMsg={() => vm.setInstallMsg(null)}
        installError={vm.installError}
        listTop={listTop}
        srcExtraNotes={vm.srcExtraNotes}
        showLoading={vm.showLoading}
        filteredOut={vm.filteredOut}
        activeFilters={vm.activeFilters}
        clearFilters={vm.clearFilters}
        t={vm.t}
      />

      <ListLayout data-testid="list-layout-llm-market">
        <VStack gap={3}>
          {vm.err ? (
            <MarketErrorNotice
              error={vm.err}
              onRetry={() => void vm.retrySearch()}
              title={vm.t("local-llm.market.error.title")}
            />
          ) : null}

          <SlowLoadingBanner
            loading={vm.showLoading}
            onRetry={() => void vm.retrySearch()}
            testId="market-slow-banner"
          />

          {vm.showLoading ? (
            <Card variant="solid" padded={false} overflow="hidden" contentXstyle={s.flushContent}>
              <Stack xstyle={s.tableScroll}>
                <MarketTableHeader t={vm.t} />
                <MarketListSkeleton />
              </Stack>
            </Card>
          ) : vm.data ? (
            vm.visibleModels.length === 0 ? (
              <Card variant="solid" padded={false}>
                <EmptyState
                  icon={<SdMarket size={24} />}
                  iconTile="page"
                  appearance="page"
                  title={
                    vm.okSrcs.length
                      ? vm.t("local-llm.market.empty.no-match")
                      : vm.t("local-llm.market.empty.no-source")
                  }
                  description={
                    vm.okSrcs.length
                      ? vm.t("local-llm.market.empty.no-match.description")
                      : vm.t("local-llm.market.empty.no-source.description")
                  }
                  actions={
                    vm.okSrcs.length ? (
                      vm.activeFilters.length > 0 ? (
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={vm.clearFilters}
                          data-testid="market-empty-clear"
                        >
                          {vm.t("local-llm.market.filter.clear")}
                        </Button>
                      ) : undefined
                    ) : (
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={() => void vm.search(true)}
                        data-testid="market-empty-retry"
                      >
                        {vm.t("local-llm.market.retry")}
                      </Button>
                    )
                  }
                />
              </Card>
            ) : (
              <Card
                variant="solid"
                padded={false}
                overflow="hidden"
                contentXstyle={s.flushContent}
                data-testid="market-table-card"
              >
                <Stack xstyle={s.tableScroll}>
                  <MarketTableHeader t={vm.t} />
                  {vm.visibleModels.map((m) => (
                    <MarketModelRow
                      key={m.id}
                      m={m}
                      engineReady={vm.engineReady}
                      taskOf={vm.taskOf}
                      curves={vm.curves}
                      ctx={vm.ctx}
                      onInstall={(model) => {
                        vm.setInstallMsg(null);
                        vm.setAskInstall(model);
                      }}
                      onRetry={vm.retryTask}
                      onCancel={vm.cancelTask}
                      onUninstall={vm.askUninstallFor}
                      onOpenDetail={vm.openDetailPage}
                      locale={vm.locale}
                      t={vm.t}
                    />
                  ))}
                </Stack>

                <HStack divider="top" gap={1.5} wrap="wrap" xstyle={s.mkNote}>
                  <Text as="span" type="supporting" weight="semibold" color="secondary">
                    {vm.t("local-llm.market.task.verifying-short")}
                  </Text>
                  <Text as="span" type="supporting" color="secondary">
                    {vm.t("local-llm.market.verify-note.body")}
                  </Text>
                </HStack>

                <Pager
                  page={vm.page}
                  hasMore={vm.hasMore}
                  sources={vm.okSrcs}
                  limit={vm.data.limit ?? PAGE_SIZE}
                  busy={vm.loading}
                  onGo={vm.goPage}
                />
              </Card>
            )
          ) : null}
        </VStack>
      </ListLayout>

      {vm.askInstall && (
        <InstallDialog
          model={vm.askInstall}
          machine={vm.mach}
          machineLoading={!vm.mach && !vm.machErr}
          machineError={vm.machErr}
          busy={vm.installing}
          onCancel={() => vm.setAskInstall(null)}
          onConfirm={vm.doInstall}
        />
      )}

      {vm.askUninstall && (
        <UninstallDialog
          local={vm.askUninstall}
          busy={vm.uninstalling}
          onCancel={() => vm.setAskUninstall(null)}
          onConfirm={vm.doUninstall}
        />
      )}
    </VStack>
  );
}
