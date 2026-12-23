import { Card, HStack, ListRow, ProgressBar, Text, VStack, type ListRowTone } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { linkLegend } from "./labels";
import { fmtBytes } from "./net-format";
import { networkStyles as styles } from "./network.stylex";
import type { NetAppRow, NetAppsResponse } from "./types";

const LINK_TONE: Record<NetAppRow["link"], ListRowTone> = {
  wan: "violet",
  proxy: "amber",
  local: "cyan",
  lan: "green",
  other: "gray",
};

export const appKey = (a: NetAppRow) => `${a.app}:${a.link}`;

export const linkBytes = (a: NetAppRow): [number, number] => {
  switch (a.link) {
    case "wan":
      return [a.wan_in, a.wan_out];
    case "proxy":
      return [a.proxy_in ?? 0, a.proxy_out ?? 0];
    case "local":
      return [a.local_in, a.local_out];
    case "lan":
      return [a.lan_in, a.lan_out];
    default:
      return [a.other_in, a.other_out];
  }
};

function Cell({
  label,
  children,
  wide,
  rest,
}: {
  label: string;
  children: React.ReactNode;
  wide?: boolean;
  rest?: boolean;
}) {
  return (
    <VStack xstyle={[styles.cell, wide && styles.cellWide, rest && styles.cellRest]}>
      <Text as="span" type="supporting" color="secondary">
        {label}
      </Text>
      <Text as="span" type="body" weight="semibold" hasTabularNumbers>
        {children}
      </Text>
    </VStack>
  );
}

export function NetAppsList({
  apps,
  hasGeo,
  selected,
  onSelect,
}: {
  apps: NetAppsResponse;
  hasGeo: boolean;
  selected: string | null;
  onSelect: (key: string) => void;
}) {
  const { t } = usePluginMessages();
  const sep = t("local-network.network.list_sep");

  const maxShare = Math.max(...apps.apps.map((a) => a.share), 0.0001);
  return (
    <Card padded={false} contentXstyle={styles.flushList} data-testid="net-apps-card">
      {apps.apps.map((a) => {
        const [bin, bout] = linkBytes(a);
        const legend = linkLegend(t, a.link, apps.legend);
        const key = appKey(a);
        return (
          <ListRow
            key={key}
            icon={
              <Text as="span" type="code" weight="bold" color="inherit">
                {a.app.slice(0, 1).toUpperCase()}
              </Text>
            }
            tone={LINK_TONE[a.link]}
            variant="monitor"
            title={a.app}
            descTag={{ label: legend.label, tone: LINK_TONE[a.link], title: legend.desc }}
            desc={[a.product, a.ifaces.join(sep)].filter(Boolean).join(" · ")}
            trailing={
              <HStack xstyle={styles.cells}>
                {hasGeo && !selected ? (
                  <Cell label={t("local-network.network.apps.col_dest")} wide>
                    {a.link !== "wan" ? (
                      <Text as="span" color="secondary" title={t("local-network.network.apps.only_wan_geo")}>
                        –
                      </Text>
                    ) : a.regions?.length ? (
                      a.regions
                        .slice(0, 3)
                        .map((r) => r.name)
                        .join(sep)
                    ) : (
                      <Text as="span" color="secondary" title={t("local-network.network.apps.geo_unknown_title")}>
                        {t("local-network.network.apps.unknown")}
                      </Text>
                    )}
                  </Cell>
                ) : null}
                <Cell label={t("local-network.network.apps.col_up")} rest={hasGeo && !selected}>
                  {fmtBytes(bout)}
                </Cell>
                <Cell label={t("local-network.network.apps.col_down")} rest>
                  {fmtBytes(bin)}
                </Cell>
                <Cell label={t("local-network.network.apps.col_share")} wide>
                  {a.link === "wan" ? (
                    <HStack align="center" gap={1.5}>
                      <ProgressBar
                        label={t("local-network.network.apps.share_label")}
                        value={a.share}
                        max={maxShare}
                        isLabelHidden
                        variant="accent"
                        xstyle={styles.shareBar}
                      />
                      {(a.share * 100).toFixed(1)}%
                    </HStack>
                  ) : (
                    <Text as="span" color="secondary" title={t("local-network.network.apps.not_counted_title")}>
                      {t("local-network.network.apps.not_counted")}
                    </Text>
                  )}
                </Cell>
              </HStack>
            }
            selected={selected === key}
            onOpen={() => onSelect(key)}
            data-testid="net-app-row"
          />
        );
      })}
    </Card>
  );
}
