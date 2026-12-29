import { useState } from "react";
import {
  Badge,
  Button,
  HStack,
  Icon,
  IconButton,
  MonitorFrame,
  SegmentedControl,
  SegmentedControlItem,
  SdChart,
  SdLayers,
  SdPulse,
  SdWifi,
  Skeleton,
  Spinner,
  StatusDot,
  Tabs,
  Text,
} from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { networkStyles as styles } from "./network.stylex";
import { isNetworkOpFailedOrTimedOut, type NetworkBannerState } from "./network-lifecycle";
import { NetAppsSection } from "./NetAppsSection";
import { NetChartsSection } from "./NetChartsSection";
import { NetErrorRow } from "./NetErrorRow";
import { NetInsights } from "./NetInsights";
import { NetAppPanel } from "./NetAppPanel";
import { appKey } from "./NetAppsList";
import { NetMetricGrid } from "./NetMetricGrid";
import { NetProbePlanDialog } from "./NetProbePlanDialog";
import { NetProbeSection } from "./NetProbeSection";
import { buildNetMetrics, type NetMetricKey } from "./net-metrics";
import { RANGES, RANGE_SHORT_KEYS, useNetworkData } from "./use-network-data";
import { refreshNetwork } from "../../state/store";

type NetTab = "all" | "probe" | "apps" | "nic";

const CARD_TAB: Record<NetMetricKey, NetTab> = {
  down: "nic",
  up: "nic",
  latency: "probe",
  reach: "probe",
  wan: "apps",
  local: "apps",
};

function formatRefreshClock(ms: number, locale: string): string {
  return new Date(ms).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
}

function NetworkRefreshButton({
  refreshing,
  disabled,
  onRefresh,
  t,
}: {
  refreshing: boolean;
  disabled: boolean;
  onRefresh: () => void;
  t: ReturnType<typeof usePluginMessages>["t"];
}) {
  return (
    <Button
      size="sm"
      variant="secondary"
      leading={
        refreshing ? <Spinner size="sm" aria-hidden="true" /> : <Icon name="refresh" size={14} aria-hidden="true" />
      }
      onClick={onRefresh}
      disabled={disabled}
      aria-busy={refreshing}
      title={t("local-network.network.refresh.hint")}
      data-testid="net-refresh"
    >
      {refreshing ? t("local-network.network.refresh.busy") : t("local-network.network.refresh.now")}
    </Button>
  );
}

function NetworkStatusBar({
  t,
  bannerState,
  opElapsedSec,
  isLive,
  sampling,
  liveMin,
  seriesCount,
  refreshClock,
}: {
  t: ReturnType<typeof usePluginMessages>["t"];
  bannerState: NetworkBannerState;
  opElapsedSec: number;
  isLive: boolean;
  sampling: string;
  liveMin: number;
  seriesCount: number;
  refreshClock: string | null;
}) {
  const isBusy = bannerState === "probing" || bannerState === "scanning";
  const badgeVariant: "neutral" | "blue" | "orange" | "red" | "green" =
    bannerState === "ready"
      ? "green"
      : bannerState === "offline" || bannerState === "error"
        ? "red"
        : bannerState === "no_perm" || bannerState === "no_devices"
          ? "orange"
          : isBusy
            ? "blue"
            : "neutral";
  const dotVariant: "success" | "warning" | "error" | "neutral" =
    bannerState === "ready"
      ? "success"
      : bannerState === "offline" || bannerState === "error"
        ? "error"
        : bannerState === "no_perm" || bannerState === "no_devices" || isBusy
          ? "warning"
          : "neutral";
  const labelKey =
    bannerState === "offline"
      ? "local-network.network.state.offline_badge"
      : bannerState === "no_perm"
        ? "local-network.network.state.no_perm_badge"
        : bannerState === "probing"
          ? "local-network.network.probe.busy"
          : bannerState === "scanning"
            ? "local-network.network.refresh.busy"
            : bannerState === "error"
              ? "local-network.network.state.error_badge"
              : bannerState === "no_devices"
                ? "local-network.network.state.no_devices_badge"
                : bannerState === "idle"
                  ? "local-network.network.live.not_sampled"
                  : "local-network.network.live.sampling";
  const badgeText = isBusy && opElapsedSec > 0 ? `${t(labelKey)} (${opElapsedSec}s)` : t(labelKey);
  return (
    <HStack gap={1.5} align="center" minWidthZero data-testid="net-live">
      {isBusy ? (
        <Spinner size="sm" aria-hidden="true" />
      ) : (
        <StatusDot variant={dotVariant} label={badgeText} />
      )}
      <Badge label={badgeText} variant={badgeVariant} data-testid="net-status-badge" />
      <Text as="span" type="supporting" color="secondary" minWidthZero maxLines={1}>
        {bannerState === "idle" ? "" : sampling}
        {isLive ? `${bannerState === "idle" ? "" : " · "}${t("local-network.network.live.window", { minutes: liveMin, count: seriesCount })}` : ""}
        {refreshClock !== null ? ` · ${t("local-network.network.refresh.last-at", { time: refreshClock })}` : ""}
      </Text>
    </HStack>
  );
}

function NetworkHeadIntro({
  n,
  loading,
  t,
}: {
  n: ReturnType<typeof useNetworkData>["n"];
  loading: boolean;
  t: ReturnType<typeof usePluginMessages>["t"];
}) {
  if (loading) return <Skeleton w={260} h={13} />;
  return (
    <>
      {n?.interface
        ? t("local-network.network.head.route", { iface: n.interface })
        : t("local-network.network.head.no_route")}
      {n?.latency_ms != null && t("local-network.network.head.latency", { ms: n.latency_ms })}
      {n?.probe_total ? t("local-network.network.head.probe", { ok: n.probe_ok ?? "–", total: n.probe_total }) : ""}
      {n?.probe_age_sec != null && t("local-network.network.head.probe_age", { seconds: n.probe_age_sec })}
    </>
  );
}

export function Network() {
  const { t, locale } = usePluginMessages();
  const data = useNetworkData();
  const [tab, setTab] = useState<NetTab>("all");
  const [selected, setSelected] = useState<string | null>(null);
  const [planOpen, setPlanOpen] = useState(false);
  const {
    n,
    live,
    isLive,
    hist,
    range,
    liveMin,
    liveSeries,
    probing,
    probeOp,
    refreshingAll,
    refreshOp,
    refreshedAt,
    opElapsedSec,
    bannerState,
    probeDisabled,
    refreshDisabled,
    probeMsg,
    apps,
    offline,
    noPerm,
  } = data;
  const askProbe = () => {
    if (probeDisabled) return;
    setPlanOpen(true);
  };
  const metrics = buildNetMetrics(data, t);
  const currentApp = apps?.apps.find((a) => appKey(a) === selected) ?? null;
  const refreshClock = refreshedAt !== null ? formatRefreshClock(refreshedAt, locale) : null;
  const showMetrics = tab === "all" || tab === "nic";
  const tabs = (
    <Tabs
      tier="board-pill"
      pattern="tabs"
      label={t("local-network.network.tabs.label")}
      value={tab}
      onChange={(value) => setTab(value as NetTab)}
      items={[
        { value: "all", label: t("local-network.network.tabs.all"), icon: SdChart, data: { tab: "all" } },
        { value: "probe", label: t("local-network.network.now.reachability"), icon: SdPulse, data: { tab: "probe" } },
        { value: "apps", label: t("local-network.network.tabs.apps"), icon: SdLayers, data: { tab: "apps" } },
        { value: "nic", label: t("local-network.network.tabs.nic"), icon: SdWifi, data: { tab: "nic" } },
      ]}
    />
  );

  const headIntro = <NetworkHeadIntro n={n} loading={live.loading} t={t} />;
  const tools = (
    <>
      <SegmentedControl
        variant="monitor"
        xstyle={styles.rangeGap}
        label={t("local-network.network.range.label")}
        value={String(range)}
        onChange={(value) => data.pickRange(Number(value))}
        data-testid="net-ranges"
      >
        {RANGES.map(([labelKey], i) => (
          <SegmentedControlItem key={labelKey} value={String(i)} label={t(RANGE_SHORT_KEYS[i])} />
        ))}
      </SegmentedControl>
      <IconButton
        label={
          probing
            ? t("local-network.network.probe.busy")
            : offline
              ? t("local-network.network.probe.offline_hint")
              : noPerm
                ? t("local-network.network.probe.no_perm_hint")
                : t("local-network.network.probe.now")
        }
        icon={probing ? <Spinner size="sm" aria-hidden="true" /> : <Icon name="pulse" size={14} />}
        size="sm"
        variant="quiet"
        radius="row"
        xstyle={styles.toolButton}
        onClick={askProbe}
        disabled={probeDisabled}
        pending={probing}
        data-testid="net-probe-now"
      />
      <NetworkRefreshButton
        refreshing={refreshingAll}
        disabled={refreshDisabled}
        onRefresh={() => void data.refreshAll()}
        t={t}
      />
    </>
  );

  const probeFailedOrTimedOut = isNetworkOpFailedOrTimedOut(probeOp);
  const refreshFailedOrTimedOut = isNetworkOpFailedOrTimedOut(refreshOp);
  const notices = (
    <>
      {offline ? (
        <MonitorFrame.ErrorRow
          code="local-network.offline"
          action={
            <Button size="sm" variant="secondary" onClick={data.retryConnection} data-testid="net-offline-retry">
              {t("local-network.network.action.retry")}
            </Button>
          }
          data-testid="net-offline-banner"
        >
          {t("local-network.network.state.offline_title")} {t("local-network.network.state.offline_body")}
        </MonitorFrame.ErrorRow>
      ) : null}
      {!offline && noPerm ? (
        <MonitorFrame.ErrorRow
          code="permission.capability_denied"
          action={
            <Button size="sm" variant="secondary" onClick={data.retryConnection} data-testid="net-no-perm-retry">
              {t("local-network.network.action.retry")}
            </Button>
          }
          data-testid="net-no-perm-banner"
        >
          {t("local-network.network.state.no_perm_title")} {t("local-network.network.state.no_perm_body")}
        </MonitorFrame.ErrorRow>
      ) : null}
      {bannerState === "no_devices" ? (
        <MonitorFrame.ErrorRow
          code="local-network.no_interface"
          action={
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void data.refreshAll()}
              disabled={refreshDisabled}
              data-testid="net-no-iface-retry"
            >
              {t("local-network.network.action.retry")}
            </Button>
          }
          data-testid="net-no-iface-banner"
        >
          {t("local-network.network.state.no_devices_title")} {t("local-network.network.state.no_devices_body")}
        </MonitorFrame.ErrorRow>
      ) : null}
      {probeFailedOrTimedOut && !offline && !noPerm ? (
        <MonitorFrame.ErrorRow
          code={probeOp.errorCode ?? "local-network.probe_failed"}
          action={
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void data.runProbe(false)}
              disabled={probeDisabled}
              data-testid="net-probe-retry-banner"
            >
              {t("local-network.network.action.retry")}
            </Button>
          }
          data-testid="net-probe-op-error"
        >
          {probeOp.phase === "timed_out"
            ? t("local-network.network.probe.timeout")
            : t("local-network.network.probe.failed")}
        </MonitorFrame.ErrorRow>
      ) : null}
      {refreshFailedOrTimedOut && !offline && !noPerm ? (
        <MonitorFrame.ErrorRow
          code={refreshOp.errorCode ?? "local-network.refresh_failed"}
          action={
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void data.refreshAll()}
              disabled={refreshDisabled}
              data-testid="net-refresh-retry-banner"
            >
              {t("local-network.network.action.retry")}
            </Button>
          }
          data-testid="net-refresh-op-error"
        >
          {refreshOp.phase === "timed_out"
            ? t("local-network.network.refresh.timeout")
            : t("local-network.network.refresh.failed", { message: refreshOp.errorMessage ?? "" })}
        </MonitorFrame.ErrorRow>
      ) : null}
      {live.error ? (
        <NetErrorRow error={live.error} onRetry={() => void refreshNetwork(true)} testId="net-live-error" />
      ) : null}
      {n?.error ? <NetErrorRow error={n.error} onRetry={() => void refreshNetwork(true)} testId="net-live-error" /> : null}
    </>
  );

  const sampling = isLive
    ? t("local-network.network.live.every_seconds", { seconds: n?.interval ?? 5 })
    : hist
      ? t("local-network.network.live.buckets", { seconds: hist.bucket_seconds, count: hist.points.length })
      : t("local-network.network.loading");
  const statusBar = (
    <NetworkStatusBar
      t={t}
      bannerState={bannerState}
      opElapsedSec={opElapsedSec}
      isLive={isLive}
      sampling={sampling}
      liveMin={liveMin}
      seriesCount={liveSeries.length}
      refreshClock={refreshClock}
    />
  );
  const statusEnd = probeMsg ? (
    <Button
      size="sm"
      variant="quiet"
      leading={probing || refreshingAll ? <Spinner size="sm" aria-hidden="true" /> : undefined}
      onClick={data.clearOpStatus}
      data-testid="network-act-msg"
    >
      {probeMsg}
    </Button>
  ) : (
    <HStack gap={1.5} align="center" minWidthZero>
      <Icon name="info" size={13} />
      <Text as="span" type="supporting" color="secondary" minWidthZero maxLines={1}>
        {t("local-network.network.status.units_note")}
      </Text>
    </HStack>
  );

  return (
    <>
      <MonitorFrame
        data-testid="net-page"
        title={t("local-network.network.title")}
        subtitle={headIntro}
        tabs={tabs}
        tools={tools}
        notices={notices}
        metrics={showMetrics ? <NetMetricGrid metrics={metrics} onOpen={(key) => setTab(CARD_TAB[key])} /> : undefined}
        sections={
          <>
            {tab === "all" ? <NetInsights data={data} onReach={() => setTab("probe")} onApp={setSelected} /> : null}
            {tab === "all" || tab === "apps" ? (
              <NetAppsSection
                data={data}
                full={tab === "apps"}
                selected={selected}
                onSelect={(key) => setSelected(selected === key ? null : key)}
              />
            ) : null}
            {tab === "all" || tab === "probe" ? (
              <NetProbeSection
                data={data}
                withFailures={tab === "probe"}
                onAskProbe={askProbe}
                probeDisabled={probeDisabled}
              />
            ) : null}
            {tab === "nic" ? <NetChartsSection data={data} /> : null}
          </>
        }
        panel={
          currentApp && apps ? (
            <NetAppPanel
              app={currentApp}
              apps={apps}
              onClose={() => setSelected(null)}
              onProbe={askProbe}
              probing={probing}
              disabled={probeDisabled}
            />
          ) : undefined
        }
        statusBar={statusBar}
        statusEnd={statusEnd}
      />
      <NetProbePlanDialog
        isOpen={planOpen}
        onOpenChange={setPlanOpen}
        probing={probing}
        onConfirm={() => {
          setPlanOpen(false);
          void data.runProbe(false);
        }}
      />
    </>
  );
}
