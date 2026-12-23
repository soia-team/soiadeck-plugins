import { Card, HStack, SegmentBar, Text, VStack } from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import { fmtBytes } from "./net-format";
import { networkStyles as styles } from "./network.stylex";
import type { NetAppHistory } from "./types";

export function NetAppsHistory({ appHist }: { appHist: NetAppHistory }) {
  const { t } = usePluginMessages();
  const sep = t("local-network.network.list_sep");
  return (
                <Card data-testid="net-apps-history">
                  <VStack gap={1}>
                    {(() => {
                      const max = Math.max(1, ...appHist.days.map((d) => d.wan_total));
                      return appHist.days.map((d) => (
                        <HStack key={d.day} align="center" gap={2}>
                          <Text as="span" type="code" color="secondary" xstyle={styles.dayLabel}>
                            {d.day.slice(5)}
                          </Text>
                          {d.wan_total > 0 ? (
                            <SegmentBar
                              xstyle={styles.bar}
                              ariaLabel={t("local-network.network.apps.hist_bar_title", {
                                cn: fmtBytes(d.cn),
                                ov: fmtBytes(d.ov),
                                unknown: fmtBytes(d.unknown),
                              })}
                              total={max}
                              showLegend={false}
                              valueFormatter={fmtBytes}
                              segments={[
                                { value: d.cn, label: t("local-network.network.apps.domestic"), tone: "success" },
                                { value: d.ov, label: t("local-network.network.apps.abroad"), tone: "pink" },
                                { value: d.unknown, label: t("local-network.network.apps.unknown"), tone: "neutral" },
                              ]}
                            />
                          ) : (
                            <Text as="span" type="supporting" color="secondary" xstyle={styles.bar}>
                              {t("local-network.network.apps.hist_zero")}
                            </Text>
                          )}
                          <Text as="span" type="supporting" hasTabularNumbers color="secondary" xstyle={styles.dayValue}>
                            {d.wan_total > 0 ? fmtBytes(d.wan_total) : "—"}
                          </Text>
                        </HStack>
                      ));
                    })()}
                    <Text as="p" type="supporting" color="secondary">
                      {t("local-network.network.apps.hist_since", { since: appHist.since })}{" "}
                      {appHist.apps
                        .slice(0, 3)
                        .map((a) => `${a.app} ${fmtBytes(a.wan_total + (a.proxy_total ?? 0))}`)
                        .join(sep) || "—"}
                      {t("local-network.network.apps.hist_tail")}
                    </Text>
                  </VStack>
                </Card>
  );
}
