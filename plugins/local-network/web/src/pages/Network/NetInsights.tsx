import { Card, ListRow, MonitorFrame } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { fmtBytes, fmtRate } from "./net-format";
import { networkStyles as styles } from "./network.stylex";
import { appKey } from "./NetAppsList";
import type { NetAppRow } from "./types";
import { HOUR_RANGE, type NetworkData } from "./use-network-data";

const SPIKE_KBPS = 2000;

export function NetInsights({
  data,
  onReach,
  onApp,
}: {
  data: NetworkData;

  onReach: () => void;

  onApp: (key: string) => void;
}) {
  const { t } = usePluginMessages();
  const { badTargets, apps, isLive, liveAgg, liveMin, probeAge } = data;
  const wanRows = (apps?.apps ?? []).filter((a: NetAppRow) => a.link === "wan");
  const top = [...wanRows].sort((a, b) => b.share - a.share)[0];
  const downPeak = liveAgg.down.peak;
  const sep = t("local-network.network.list_sep");
  const rows = [];
  if (badTargets.length > 0) {
    rows.push(
      <ListRow
        variant="monitor"
        key="bad"
        icon="pulse"
        tone="amber"
        title={t("local-network.network.insight.bad_line", { names: badTargets.map((x) => x.name).join(sep) })}
        desc={t("local-network.network.insight.bad_desc")}
        trailing={probeAge == null ? undefined : t("local-network.network.insight.seconds_ago", { seconds: probeAge })}
        status={{ label: t("local-network.network.now.reachability"), tone: "amber" }}
        ago={t("local-network.network.insight.ago_now")}
        onOpen={onReach}
        data-testid="net-insight-bad"
      />,
    );
  }
  if (top && top.share > 0) {
    rows.push(
      <ListRow
        variant="monitor"
        key="top"
        icon="chart"
        tone="violet"
        title={t("local-network.network.insight.top_line", { app: top.app, percent: (top.share * 100).toFixed(0) })}
        desc={t("local-network.network.insight.top_desc")}
        trailing={fmtBytes(top.wan_total)}
        chips={[{ label: t("local-network.network.insight.tag_apps"), tone: "cyan" }]}
        ago={t("local-network.network.insight.ago_today")}
        onOpen={() => onApp(appKey(top))}
        data-testid="net-insight-top"
      />,
    );
  }
  if (isLive && downPeak != null && downPeak > SPIKE_KBPS) {
    rows.push(
      <ListRow
        variant="monitor"
        key="spike"
        icon="zap"
        tone="cyan"
        title={t("local-network.network.insight.spike_line", { minutes: liveMin, rate: fmtRate(downPeak) })}
        desc={t("local-network.network.insight.spike_desc")}
        trailing={fmtRate(downPeak)}
        chips={[{ label: t("local-network.network.insight.tag_rate"), tone: "cyan" }]}
        ago={t("local-network.network.insight.ago_now")}
        onOpen={() => data.pickRange(HOUR_RANGE)}
        data-testid="net-insight-spike"
      />,
    );
  }
  if (rows.length === 0) return null;
  return (
    <MonitorFrame.Section
      title={t("local-network.network.insight.title")}
      hint={t("local-network.network.insight.hint")}
      data-testid="net-insights"
    >
      <Card padded={false} contentXstyle={styles.flushList}>
        {rows}
      </Card>
    </MonitorFrame.Section>
  );
}
