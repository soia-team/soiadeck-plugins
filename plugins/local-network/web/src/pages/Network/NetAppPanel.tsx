import {
  Button,
  Card,
  HStack,
  Icon,
  IconTile,
  ProgressBar,
  SegmentBar,
  Spinner,
  Text,
  VStack,
  MonitorFrame,
} from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { linkBytes } from "./NetAppsList";
import { fmtBytes, splitBytes } from "./net-format";
import { linkLegend } from "./labels";
import { networkStyles as styles } from "./network.stylex";
import type { NetAppRow, NetAppsResponse } from "./types";

const LINK_STATUS = { wan: "info", proxy: "info", local: "ok", lan: "ok", other: "neutral" } as const;
const REGION_TONE = ["success", "pink", "neutral"] as const;

function Tile({ label, bytes, percent, note }: { label: string; bytes: number; percent: number; note: string }) {
  const [num, unit] = splitBytes(bytes);
  return (
    <Card variant="inset" data-testid="net-panel-tile">
      <VStack gap={1.5} minWidthZero>
        <Text as="span" type="supporting" weight="semibold" color="secondary">
          {label}
        </Text>
        <HStack gap={1.5} align="end">
          <Text as="span" type="display-3" weight="semibold" hasTabularNumbers>
            {num}
          </Text>
          <Text as="span" type="supporting" color="secondary">
            {unit}
          </Text>
        </HStack>
        <ProgressBar label={label} value={percent} max={100} isLabelHidden variant="accent" />
        <Text as="span" type="supporting" color="secondary">
          {note}
        </Text>
      </VStack>
    </Card>
  );
}

export function NetAppPanel({
  app,
  apps,
  onClose,
  onProbe,
  probing,
  disabled,
}: {
  app: NetAppRow;
  apps: NetAppsResponse;
  onClose: () => void;
  onProbe: () => void;
  probing: boolean;
  disabled?: boolean;
}) {
  const { t } = usePluginMessages();
  const sep = t("local-network.network.list_sep");
  const [bin, bout] = linkBytes(app);
  const wan = apps.totals?.wan;
  const legend = linkLegend(t, app.link, apps.legend);
  const pct = (v: number, total: number | undefined) => (total && total > 0 ? Math.min(100, (v / total) * 100) : 0);
  const regionSum = Math.max(1, app.cn_total + app.ov_total + app.region_unknown);
  const regionPct = (v: number) => `${Math.round((v / regionSum) * 100)}%`;
  const regions = app.link === "wan" ? [...app.regions].sort((a, b) => b.bytes - a.bytes) : [];
  const top = regions[0];
  const regionTotal = regions.reduce((s, r) => s + r.bytes, 0);
  return (
    <MonitorFrame.Panel
      icon={<IconTile icon={app.link === "wan" ? "globe" : "plug"} size="lg" status={LINK_STATUS[app.link]} />}
      title={app.app}
      sub={[legend.label, app.product, app.ifaces.join(sep)].filter(Boolean).join(" · ")}
      closeLabel={t("local-network.network.panel.close")}
      onClose={onClose}
      foot={
        <Button
          size="md"
          variant="primary"
          xstyle={styles.panelAction}
          leading={probing ? <Spinner size="sm" aria-hidden="true" /> : <Icon name="pulse" size={14} />}
          onClick={onProbe}
          disabled={disabled ?? probing}
          isLoading={probing}
          data-testid="net-panel-probe"
        >
          {probing ? t("local-network.network.probe.busy") : t("local-network.network.probe.now")}
        </Button>
      }
    >
      <HStack gap={2} data-testid="net-panel-tiles">
        <Tile
          label={t("local-network.network.chart.down")}
          bytes={bin}
          percent={pct(bin, wan?.bytes_in)}
          note={t("local-network.network.panel.today", { bytes: fmtBytes(bin) })}
        />
        <Tile
          label={t("local-network.network.chart.up")}
          bytes={bout}
          percent={pct(bout, wan?.bytes_out)}
          note={t("local-network.network.panel.today", { bytes: fmtBytes(bout) })}
        />
      </HStack>
      <Card variant="inset" data-testid="net-panel-dest">
        <VStack gap={1.5}>
          <Text as="span" type="supporting" weight="semibold" color="secondary">
            {t("local-network.network.panel.dest_title", { app: app.app })}
          </Text>
          {top && regionTotal > 0 ? (
            <>
              <Text as="span" type="body" weight="medium">
                {t("local-network.network.panel.dest_top", {
                  name: top.name,
                  percent: Math.round((top.bytes / regionTotal) * 100),
                })}
              </Text>
              <SegmentBar
                ariaLabel={t("local-network.network.apps.hist_bar_title", {
                  cn: fmtBytes(app.cn_total),
                  ov: fmtBytes(app.ov_total),
                  unknown: fmtBytes(app.region_unknown),
                })}
                total={regionTotal}
                showLegend={false}
                valueFormatter={fmtBytes}
                segments={regions.map((r, i) => ({ value: r.bytes, label: r.name, tone: REGION_TONE[Math.min(i, 2)] }))}
              />
              {regions.map((r) => (
                <HStack key={r.iso} align="center" gap={2} data-testid="net-panel-region">
                  <VStack xstyle={styles.grow} minWidthZero>
                    <Text as="span" type="body" weight="semibold">
                      {r.name}
                    </Text>
                    <Text as="span" type="supporting" color="secondary">
                      {`${r.iso === "cn" ? t("local-network.network.apps.domestic") : t("local-network.network.apps.abroad")} · ${r.iso.toUpperCase()}`}
                    </Text>
                  </VStack>
                  <Text as="span" type="supporting" color="secondary">
                    {Math.round((r.bytes / regionTotal) * 100)}%
                  </Text>
                  <Text as="span" type="body" weight="semibold" hasTabularNumbers>
                    {fmtBytes(r.bytes)}
                  </Text>
                </HStack>
              ))}
              <HStack gap={3} wrap="wrap">
                <Text as="span" type="supporting" color="secondary" hasTabularNumbers>
                  {t("local-network.network.apps.domestic")} {regionPct(app.cn_total)}
                </Text>
                <Text as="span" type="supporting" color="secondary" hasTabularNumbers>
                  {t("local-network.network.apps.abroad")} {regionPct(app.ov_total)}
                </Text>
                <Text as="span" type="supporting" color="secondary" hasTabularNumbers>
                  {t("local-network.network.panel.unknown_region")} {regionPct(app.region_unknown)}
                </Text>
                <Text as="span" type="supporting" color="secondary" hasTabularNumbers>
                  {t("local-network.network.panel.of_wan", { percent: (app.share * 100).toFixed(1) })}
                </Text>
              </HStack>
            </>
          ) : (
            <Text as="span" type="supporting" color="secondary">
              {t("local-network.network.panel.dest_none")}
            </Text>
          )}
          <Text as="p" type="supporting" color="secondary">
            {t("local-network.network.panel.note")}
          </Text>
        </VStack>
      </Card>
    </MonitorFrame.Panel>
  );
}
