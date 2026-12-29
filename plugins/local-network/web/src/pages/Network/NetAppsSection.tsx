import { Button, Card, EmptyState, Icon, MonitorFrame, Skeleton, Spinner, Text, VStack } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { NetAppsHistory } from "./NetAppsHistory";
import { NetAppsList } from "./NetAppsList";
import { NetErrorRow } from "./NetErrorRow";
import { geoNote } from "./labels";
import { ageNote, fmtBytes } from "./net-format";
import type { NetworkData } from "./use-network-data";

export function NetAppsSection({
  data,
  full,
  selected,
  onSelect,
}: {
  data: NetworkData;

  full: boolean;
  selected: string | null;
  onSelect: (key: string) => void;
}) {
  const { t, locale } = usePluginMessages();
  const { apps, appsErr, loadApps, refreshingAll, probing, refreshDisabled, appHist, appHistOpen, retryAppHist } = data;
  const appRows = apps?.apps ?? [];
  const hasGeo = Boolean(
    apps?.geoip?.ready || (apps?.region_totals && (apps.region_totals.cn > 0 || apps.region_totals.ov > 0)),
  );

  let body;
  if (appsErr && !apps) {
    body = <NetErrorRow error={appsErr} onRetry={() => void loadApps(true)} testId="net-apps-error" />;
  } else if (!apps) {
    body = <Skeleton w="100%" h={160} r={10} />;
  } else if (apps.error) {
    body = <NetErrorRow error={apps.error} onRetry={() => void loadApps(true)} testId="net-apps-error" />;
  } else if (!appRows.length) {
    body = (
      <EmptyState
        icon={<Icon name="chart" size="lg" />}
        title={t("local-network.network.apps.empty")}
        description={t("local-network.network.apps.empty.description")}
        actions={
          <Button
            size="md"
            variant="secondary"
            leading={refreshingAll ? <Spinner size="sm" aria-hidden="true" /> : undefined}
            onClick={() => void data.refreshAll()}
            disabled={refreshDisabled || refreshingAll || probing}
            isLoading={refreshingAll}
          >
            {refreshingAll ? t("local-network.network.refresh.busy") : t("local-network.network.refresh.now")}
          </Button>
        }
        data-testid="net-apps-empty"
      />
    );
  } else {
    body = <NetAppsList apps={apps} hasGeo={hasGeo} selected={selected} onSelect={onSelect} />;
  }

  return (
    <>
      <MonitorFrame.Section
        title={t("local-network.network.apps.title")}
        hint={
          apps
            ? t("local-network.network.apps.extra", {
                day: apps.day,
                bytes: fmtBytes(apps.wan_total),
                seconds: apps.interval,
                rounds: apps.samples.toLocaleString(locale),
              })
            : undefined
        }
        data-testid="net-apps"
      >
        {body}
      </MonitorFrame.Section>
      {full && apps && !apps.error ? (
        <>
          <Card data-testid="net-apps-notes">
            <VStack gap={1}>
              <Text as="p" type="supporting" color="secondary" data-testid="net-apps-note">
                {geoNote(t, apps)}
                {apps.geoip?.ready && (
                  <>
                    {" "}
                    {t("local-network.network.apps.geo_db")}
                    <Text as="span" type="code">
                      {apps.geoip.database_type ?? "?"}
                    </Text>
                    {apps.geoip.build_epoch ? (
                      <>
                        {t("local-network.network.apps.geo_built")}{" "}
                        <Text as="span" size="xsm" weight="bold" color="secondary">
                          {new Date(apps.geoip.build_epoch * 1000).toLocaleDateString(locale)}
                        </Text>
                        {ageNote(apps.geoip.build_epoch, t)}
                      </>
                    ) : null}
                    {t("local-network.network.apps.geo_end")}
                  </>
                )}
              </Text>
              <Text as="p" type="supporting" color="secondary">
                {t("local-network.network.apps.scope_open")}
                <Text as="span" type="code">
                  nettop
                </Text>
                {t("local-network.network.apps.scope_tool_suffix")}
                {apps.interval}
                {t("local-network.network.apps.scope_seconds_round")}
                {apps.last_cost_ms ?? "–"}
                {t("local-network.network.apps.scope_ms_tail")}
                <Text as="span" size="xsm" weight="bold" color="secondary">
                  {t("local-network.network.apps.scope_floor")}
                </Text>
                {t("local-network.network.apps.scope_tail")}
                {apps.truncated > 0 &&
                  t("local-network.network.apps.scope_truncated", { total: apps.app_count, shown: apps.apps.length })}
                {!apps.db && t("local-network.network.apps.scope_nodb")}
              </Text>
            </VStack>
          </Card>
          <MonitorFrame.Section
            title={t("local-network.network.apps.hist_title")}
            hint={
              <Button size="sm" variant="secondary" onClick={data.toggleAppHist} data-testid="net-apps-history-toggle">
                {appHistOpen
                  ? t("local-network.network.apps.history_collapse")
                  : t("local-network.network.apps.history_expand")}
              </Button>
            }
          >
            {appHistOpen ? (
              appHist?.error ? (
                <NetErrorRow error={appHist.error} onRetry={retryAppHist} testId="net-apps-history-error" />
              ) : !appHist ? (
                <Skeleton w="100%" h={90} r={8} />
              ) : (
                <NetAppsHistory appHist={appHist} />
              )
            ) : null}
          </MonitorFrame.Section>
        </>
      ) : null}
    </>
  );
}
