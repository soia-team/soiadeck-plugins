import {
  Badge,
  Button,
  Card,
  EmptyState,
  Grid,
  HStack,
  Icon,
  MonitorFrame,
  Skeleton,
  Sparkline,
  Spinner,
  StatusDot,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import { colorVars } from "@soiadeck/ui-system-ts/tokens.stylex";
import { usePluginMessages } from "../../i18n";
import { NetErrorRow } from "./NetErrorRow";
import { targetName } from "./labels";
import { clock } from "./net-format";
import { networkStyles as styles } from "./network.stylex";
import type { NetworkData } from "./use-network-data";

export function NetProbeSection({
  data,
  withFailures,
  onAskProbe,
  probeDisabled,
}: {
  data: NetworkData;
  withFailures: boolean;
  onAskProbe: () => void;
  probeDisabled: boolean;
}) {
  const { t } = usePluginMessages();
  const { probe, probeErr, probeAge, isLive, hist, probeTrail, probing, opElapsedSec, probeOk, probeTotal } = data;
  let body;
  if (probeErr && !probe) {
    body = (
      <NetErrorRow
        error={probeErr}
        onRetry={probeDisabled ? undefined : () => void data.runProbe(false)}
        testId="net-probe-error"
      />
    );
  } else if (probing && !probe) {
    body = (
      <Card data-testid="net-probe-scanning">
        <VStack gap={2}>
          <HStack align="center" gap={2}>
            <Spinner size="sm" aria-hidden="true" />
            <Badge
              variant="blue"
              label={
                opElapsedSec > 0
                  ? `${t("local-network.network.probe.busy")} (${opElapsedSec}s)`
                  : t("local-network.network.probe.busy")
              }
            />
            <Text as="span" type="supporting" color="secondary">
              {t("local-network.network.probe.running")}
            </Text>
          </HStack>
          <Skeleton w="100%" h={90} r={10} />
        </VStack>
      </Card>
    );
  } else if (!probe) {
    body = (
      <Card data-testid="net-probe-empty">
        <EmptyState
          isCompact
          icon={<Icon name="pulse" size="lg" />}
          title={t("local-network.network.probe.idle_title")}
          description={
            probeTotal != null
              ? t("local-network.network.probe.idle_summary_desc", { ok: probeOk ?? "–", total: probeTotal })
              : t("local-network.network.probe.idle_desc")
          }
          actions={
            <Button
              size="sm"
              variant="primary"
              onClick={onAskProbe}
              disabled={probeDisabled}
              isLoading={probing}
              data-testid="net-probe-empty-action"
            >
              {probing ? t("local-network.network.probe.busy") : t("local-network.network.probe.now")}
            </Button>
          }
        />
      </Card>
    );
  } else {
    body = (
      <VStack gap={2}>
        {probing ? (
          <HStack align="center" gap={2} role="status" data-testid="net-probe-refreshing-banner">
            <Spinner size="sm" aria-hidden="true" />
            <Badge
              variant="blue"
              label={
                opElapsedSec > 0
                  ? `${t("local-network.network.probe.busy")} (${opElapsedSec}s)`
                  : t("local-network.network.probe.busy")
              }
            />
            <Text as="span" type="supporting" color="secondary">
              {t("local-network.network.probe.running")}
            </Text>
          </HStack>
        ) : null}
        <Grid fold={{ max: 3, minTrack: "card" }} gap={3} data-testid="net-probe-grid">
          {probe.targets.map((target) => (
            <Card
              key={target.url}
              variant={target.ok ? "flat" : "red"}
              data-testid="net-probe-card"
              data-ok={target.ok ? "true" : "false"}
            >
              <VStack gap={1} minWidthZero>
                <HStack align="center" gap={1} minWidthZero>
                  <StatusDot
                    variant={target.ok ? "success" : "error"}
                    label={target.ok ? t("local-network.network.probe.ok") : t("local-network.network.probe.unreachable")}
                  />
                  <Text as="span" type="supporting" weight="medium" minWidthZero title={target.error ?? target.url}>
                    {targetName(t, target)}
                  </Text>
                </HStack>
                <HStack align="end" gap={1}>
                  <Text as="span" type="display-3" weight="semibold" hasTabularNumbers>
                    {target.ms ?? "—"}
                  </Text>
                  <Text as="span" type="supporting" color="secondary">
                    {target.ms == null ? t("local-network.network.probe.unreachable") : "ms"}
                  </Text>
                </HStack>
                <Sparkline
                  values={probeTrail[target.url] ?? []}
                  color={target.ok ? colorVars["--color-text-green"] : colorVars["--color-text-red"]}
                  height={24}
                  fill="none"
                  strokeWidth={1.6}
                  emptyMode="baseline"
                  fmt={(v) => `${Math.round(v)} ms`}
                />
              </VStack>
            </Card>
          ))}
        </Grid>
      </VStack>
    );
  }
  const failures = withFailures && !isLive && hist ? hist.probe_failures : [];
  return (
    <>
      <MonitorFrame.Section
        title={t("local-network.network.probe.title")}
        hint={
          probeAge == null
            ? t("local-network.network.probe.head_idle")
            : t("local-network.network.probe.head_age", { seconds: probeAge })
        }
        data-testid="net-probe"
      >
        {body}
        <Text as="p" type="supporting" color="secondary" xstyle={styles.note}>
          {t("local-network.network.probe.note_a")}
          <Text as="span" weight="bold" color="secondary">
            {t("local-network.network.probe.note_strong")}
          </Text>
          {t("local-network.network.probe.note_b")}
        </Text>
      </MonitorFrame.Section>
      {failures.length > 0 ? (
        <MonitorFrame.Section
          title={t("local-network.network.fail.title")}
          hint={t("local-network.network.fail.extra", { count: failures.length })}
          data-testid="net-fail"
        >
          <Card padded={false} data-testid="net-fail-card">
            <Table density="compact" textOverflow="wrap" xstyle={styles.dataTable}>
              <TableHeader>
                <TableRow>
                  <TableHeaderCell>{t("local-network.network.fail.col_time")}</TableHeaderCell>
                  <TableHeaderCell>{t("local-network.network.fail.col_target")}</TableHeaderCell>
                  <TableHeaderCell>{t("local-network.network.fail.col_status")}</TableHeaderCell>
                  <TableHeaderCell>{t("local-network.network.fail.col_reason")}</TableHeaderCell>
                </TableRow>
              </TableHeader>
              <TableBody>
                {failures.slice(0, 12).map((f, i) => (
                  <TableRow key={i}>
                    <TableCell>
                      <Text as="span" type="code">
                        {clock(f.ts)}
                      </Text>
                    </TableCell>
                    <TableCell>{targetName(t, { name: f.target, url: f.url })}</TableCell>
                    <TableCell>
                      <Text as="span" type="code">
                        {f.http_status ?? "—"}
                      </Text>
                    </TableCell>
                    <TableCell xstyle={styles.reasonCell}>
                      <Text as="span" title={f.error ?? undefined}>
                        {f.error ?? "—"}
                      </Text>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Card>
        </MonitorFrame.Section>
      ) : null}
    </>
  );
}
