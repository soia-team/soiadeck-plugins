import {
  ActionConfirmDialog,
  Banner,
  Button,
  Card,
  DetailFrame,
  DetailState,
  EmptyState,
  HStack,
  SdData,
  Skeleton,
  Stack,
  StatGrid,
  StatTile,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import { serviceNotice } from "../../lib/shared-service";
import { useLocale } from "@soiadeck/i18n-ts";
import { TrustRemoteCodeDialog } from "../../components/TrustRemoteCodeDialog";
import { ModelDetailChartsCard } from "./ModelDetailChartsCard";
import { ModelDetailEventsCard } from "./ModelDetailEventsCard";
import { ModelDetailActions, ModelDetailMeta, ModelDetailStatus } from "./ModelDetailHeaderActions";
import { ModelDetailLaunchParamsCard } from "./ModelDetailLaunchParamsCard";
import { ModelDetailAssetsCard, ModelDetailRuntimeCard } from "./ModelDetailSidebar";
import { ModelDetailAvailabilityCard, ModelDetailStatsSection } from "./ModelDetailStatsAndAvailability";
import { ModelDetailTestsCard } from "./ModelDetailTestsCard";
import { modelDetailStyles as s } from "./model-detail.stylex";
import { useModelDetail } from "./use-model-detail";
import type { Model } from "../../types/dto";

function detailSubtitle(
  detail: Model | null,
  refreshedAt: number | null,
  formatTime: (value: number) => string,
  t: ReturnType<typeof useModelDetail>["t"],
) {
  if (!detail) return undefined;
  const refreshedAtLabel =
    refreshedAt !== null ? t("local-llm.model-detail.meta.refreshed-at", { time: formatTime(refreshedAt) }) : undefined;
  return <ModelDetailMeta detail={detail} refreshedAt={refreshedAtLabel} />;
}

function ModelDetailSkeleton({ labels }: { labels: string[] }) {
  return (
    <VStack gap={4} xstyle={s.page} data-testid="model-detail-skeleton">
      <StatGrid variant="strip">
        {labels.map((label) => (
          <StatTile key={label} shape="strip" label={label} isLoading />
        ))}
        <VStack gap={2} xstyle={s.fitCell}>
          <Skeleton w={120} h={20} r={8} />
          <Skeleton w="90%" h={14} />
        </VStack>
      </StatGrid>
      <Stack xstyle={s.middleRow}>
        <Card>
          <Skeleton w="40%" h={18} />
          <Skeleton w="100%" h={150} r={10} />
        </Card>
        <Card>
          <Skeleton w="45%" h={18} />
          <Skeleton w="100%" h={150} r={10} />
        </Card>
      </Stack>
      <Stack xstyle={s.lowerRow}>
        <Card>
          <Skeleton w="35%" h={18} />
          <Skeleton w="100%" h={140} r={10} />
        </Card>
        <Card>
          <Skeleton w="35%" h={18} />
          <Skeleton w="100%" h={140} r={10} />
        </Card>
      </Stack>
    </VStack>
  );
}

/**
 * Model detail page: 5-KPI strip, 2:1 resource charts & 5-week availability matrix, and 2x2 lower cards.
 */
export function ModelDetail({
  name,
  onBack,
  onOpen,
}: {
  name: string;
  onBack: () => void;
  onOpen?: (sub: "chat" | "logs", arg: string) => void;
}) {
  const { t: platformT, formatTime } = useLocale();
  const vm = useModelDetail(name);

  const chartErrorBanner = vm.histErr ? (
    <Banner
      tier="note"
      status="error"
      title={vm.histErr}
      endContent={
        <Button size="sm" variant="primary" onClick={() => vm.reload()}>
          {vm.t("local-llm.model-detail.retry")}
        </Button>
      }
    />
  ) : vm.histNotice ? (
    <Banner
      tier="note"
      status="error"
      title={vm.histNotice}
      endContent={
        <Button size="sm" variant="primary" onClick={() => vm.reload()}>
          {vm.t("local-llm.model-detail.retry")}
        </Button>
      }
    />
  ) : null;

  return (
    <DetailFrame
      moduleLabel={platformT("platform.detail.model.module")}
      listLabel={platformT("platform.detail.model.list")}
      currentLabel={name}
      title={name}
      breadcrumbLabel={platformT("platform.detail.breadcrumb")}
      headerLayout="stacked"
      responsive
      status={vm.detail ? <ModelDetailStatus detail={vm.detail} op={vm.op} t={vm.t} /> : null}
      subtitle={detailSubtitle(vm.detail, vm.refreshedAt, formatTime, vm.t)}
      backLabel={platformT("platform.detail.back")}
      onBack={onBack}
      actions={
        <ModelDetailActions
          name={name}
          detail={vm.detail}
          loading={vm.loading}
          rescanning={vm.rescanning}
          busy={vm.busy}
          confirmStop={vm.confirmStop}
          setConfirmStop={vm.setConfirmStop}
          onTest={vm.runTest}
          onAct={vm.act}
          onReload={vm.reload}
          onOpen={onOpen}
          t={vm.t}
        />
      }
    >
      {vm.detailErr && !vm.detail ? (
        <DetailState
          kind={vm.unauthorized ? "unauthorized" : "error"}
          title={platformT(vm.unauthorized ? "platform.detail.state.unauthorized" : "platform.detail.state.error")}
          message={vm.detailErr}
          retryLabel={platformT("platform.detail.state.retry")}
          onRetry={vm.reload}
        />
      ) : vm.loading && !vm.detail ? (
        <ModelDetailSkeleton labels={vm.kpiItems.map((item) => item.label)} />
      ) : !vm.detail ? (
        <EmptyState
          icon={<SdData size={24} />}
          title={vm.t("local-llm.detail.empty.title")}
          description={vm.t("local-llm.detail.empty.description")}
          actions={
            <Button size="sm" variant="secondary" onClick={onBack}>
              {platformT("platform.detail.back")}
            </Button>
          }
          data-testid="model-detail-empty"
        />
      ) : (
        <VStack gap={4} xstyle={s.page} data-testid="llm-model-detail-page">
          {vm.detailErr && (
            <Banner
              tier="note"
              status="error"
              title={vm.t("local-llm.model-detail.msg.refresh-failed")}
              description={vm.detailErr}
              endContent={
                <Button size="sm" variant="primary" onClick={() => vm.reload()}>
                  {vm.t("local-llm.model-detail.retry")}
                </Button>
              }
            />
          )}

          {vm.detail.runnable === false && !vm.detail.running && (
            <Banner
              tier="note"
              status="warning"
              title={vm.t("local-llm.models.row.unsupported")}
              description={vm.detail.unsupported_reason ?? undefined}
              data-testid="model-detail-unsupported-banner"
            />
          )}

          {vm.visibleActMsg && (
            <Banner
              tier="note"
              status={vm.visibleActMsg.bad ? "error" : "info"}
              title={vm.visibleActMsg.text}
              endContent={
                vm.visibleActMsg.bad && (vm.visibleActMsg.retryKind || (vm.visibleActMsg.logModel && onOpen)) ? (
                  <HStack gap={1.5}>
                    {vm.visibleActMsg.retryKind && (
                      <Button
                        size="sm"
                        variant="primary"
                        onClick={() =>
                          vm.visibleActMsg!.retryKind === "test"
                            ? void vm.runTest()
                            : void vm.act(vm.visibleActMsg!.retryKind!)
                        }
                        data-testid="model-detail-message-retry"
                      >
                        {vm.t("local-llm.model-detail.retry")}
                      </Button>
                    )}
                    {vm.visibleActMsg.logModel && onOpen && (
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => onOpen("logs", vm.visibleActMsg!.logModel!)}
                        data-testid="model-detail-message-logs"
                      >
                        {vm.t("local-llm.models.title.logs")}
                      </Button>
                    )}
                  </HStack>
                ) : undefined
              }
              isDismissable
              onDismiss={vm.dismissActMsg}
            />
          )}

          <ModelDetailStatsSection
            kpiItems={vm.kpiItems}
            fitCard={vm.fitCard}
            loading={vm.loading}
            hasDetail={Boolean(vm.detail)}
            histNotice={vm.histNotice}
            historyError={vm.historyError}
            t={vm.t}
          />

          <Stack xstyle={s.middleRow}>
            <ModelDetailChartsCard
              rangeLabel={vm.rangeLabel}
              hours={vm.hours}
              setHours={vm.setHours}
              histNotice={vm.histNotice}
              histData={vm.histData}
              errorBanner={chartErrorBanner}
              memSeries={vm.memSeries}
              memTicks={vm.memTicks}
              pointTimes={vm.pointTimes}
              tokSeries={vm.tokSeries}
              tokTicks={vm.tokTicks}
              tokTimes={vm.tokTimes}
              gpuSeries={vm.gpuSeries}
              gpuTicks={vm.gpuTicks}
              gpuTimes={vm.gpuTimes}
              peakRss={vm.peakRss}
              avgRss={vm.avgRss}
              locale={vm.locale}
              t={vm.t}
            />

            <ModelDetailAvailabilityCard
              daily={vm.daily}
              heatmapDays={vm.heatmapDays}
              ranDays={vm.ranDays}
              judgedDays={vm.judgedDays}
              okDays={vm.okDays}
              untestedDays={vm.untestedDays}
              histNotice={vm.histNotice}
              loading={!vm.histData && !vm.histErr}
              locale={vm.locale}
              t={vm.t}
            />
          </Stack>

          <Stack xstyle={s.lowerRow}>
            <ModelDetailTestsCard
              histNotice={vm.histNotice}
              testStats={vm.testStats}
              testsDesc={vm.testsDesc}
              t={vm.t}
            />
            <ModelDetailEventsCard histNotice={vm.histNotice} events={vm.events} t={vm.t} />
          </Stack>

          <ModelDetailLaunchParamsCard detail={vm.detail} t={vm.t} />

          <Stack xstyle={s.lowerRow}>
            <ModelDetailAssetsCard detail={vm.detail} t={vm.t} />
            <ModelDetailRuntimeCard
              detail={vm.detail}
              gateway={vm.gateway}
              routerProbing={vm.routerProbing}
              routerPort={vm.routerPort}
              binding={vm.binding}
              onRebind={vm.rebind}
              trustBusy={vm.trustBusy}
              onToggleTrust={vm.onToggleTrust}
              t={vm.t}
            />
          </Stack>

          {vm.sharedConfirm && (
            <ActionConfirmDialog
              isOpen
              onOpenChange={(open) => {
                if (!open) vm.setSharedConfirm(null);
              }}
              tone="danger"
              title={vm.t(
                vm.sharedConfirm.kind === "stop"
                  ? "local-llm.model-detail.action.confirm-stop"
                  : vm.sharedConfirm.canReassignPort
                    ? "local-llm.models.action.stop-and-start"
                    : "local-llm.model-detail.action.start",
              )}
              cancelLabel={vm.t("local-llm.model-detail.action.cancel")}
              confirmLabel={vm.t(
                vm.sharedConfirm.kind === "stop"
                  ? "local-llm.model-detail.action.confirm-stop"
                  : vm.sharedConfirm.canReassignPort
                    ? "local-llm.models.action.stop-and-start"
                    : "local-llm.model-detail.action.start",
              )}
              footer={
                vm.sharedConfirm.kind === "start" && vm.sharedConfirm.canReassignPort ? (
                  <HStack gap={2}>
                    <Button size="sm" variant="ghost" onClick={() => vm.setSharedConfirm(null)}>
                      {vm.t("local-llm.model-detail.action.cancel")}
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => void vm.act("start", [], { reassignPort: true })}
                      data-testid="model-detail-confirm-reassign-port"
                    >
                      {vm.t("local-llm.models.action.reassign-port-start")}
                    </Button>
                    <Button
                      size="sm"
                      variant="destructive"
                      onClick={() => void vm.act("start", vm.sharedConfirm!.others)}
                      data-testid="model-detail-confirm-stop-and-start"
                    >
                      {vm.t("local-llm.models.action.stop-and-start")}
                    </Button>
                  </HStack>
                ) : undefined
              }
              onConfirm={() => void vm.act(vm.sharedConfirm!.kind, vm.sharedConfirm!.others)}
              data-testid="model-detail-shared-confirm"
            >
              <Text>
                {serviceNotice(vm.t, vm.sharedConfirm.kind, vm.detail?.service, vm.sharedConfirm.others, {
                  port: vm.sharedConfirm.port,
                  conflictKind: vm.sharedConfirm.conflictKind,
                })}
              </Text>
            </ActionConfirmDialog>
          )}
          {vm.trustConfirmOpen && (
            <TrustRemoteCodeDialog
              model={vm.detail}
              busy={vm.trustBusy}
              onCancel={vm.onCancelTrust}
              onConfirm={vm.onConfirmTrust}
            />
          )}
        </VStack>
      )}
    </DetailFrame>
  );
}
