import {
  Badge,
  Banner,
  Card,
  CardHead,
  EmptyState,
  SdBeaker,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  Text,
} from "@soiadeck/ui-system-ts";
import type { PluginT } from "../../i18n";
import { fmtMs, stamp } from "./model-detail-format";
import { modelDetailStyles as s } from "./model-detail.stylex";
import type { ModelHistoryData, ModelHistoryTest } from "./types";

export function ModelDetailTestsCard({
  histNotice,
  testStats,
  testsDesc,
  t,
}: {
  histNotice: string | null;
  testStats: ModelHistoryData["test_stats"] | undefined;
  testsDesc: ModelHistoryTest[];
  t: PluginT;
}) {
  const count = testStats?.count ?? testsDesc.length;

  return (
    <Card padded={false} data-testid="model-detail-tests-card">
      <CardHead
        density="flush"
        icon={SdBeaker}
        title={t("local-llm.model-detail.tests.title")}
        sub={
          histNotice
            ? t("local-llm.model-detail.history.unavailable")
            : count > 0
              ? t("local-llm.detail.tests.runs-count", { count })
              : undefined
        }
      />
      {histNotice ? (
        <Stack padding={4}>
          <Banner tier="note" status="warning" title={histNotice} />
        </Stack>
      ) : testsDesc.length === 0 ? (
        <EmptyState
          isCompact
          icon={<SdBeaker size={20} />}
          title={t("local-llm.model-detail.tests.empty")}
          data-testid="model-detail-tests-empty"
        />
      ) : (
        <Stack xstyle={s.flushCardBody}>
          <Table density="compact" dividers="rows" textOverflow="wrap" data-testid="model-detail-tests-table">
            <TableHeader>
              <TableRow isHeaderRow>
                <TableHeaderCell scope="col">{t("local-llm.model-detail.tests.col.time")}</TableHeaderCell>
                <TableHeaderCell scope="col" xstyle={s.alignEnd}>
                  {t("local-llm.model-detail.tests.col.ttft")}
                </TableHeaderCell>
                <TableHeaderCell scope="col" xstyle={s.alignEnd}>
                  {t("local-llm.model-detail.tests.col.throughput")}
                </TableHeaderCell>
                <TableHeaderCell scope="col" xstyle={s.alignEnd}>
                  {t("local-llm.model-detail.tests.col.tokens")}
                </TableHeaderCell>
                <TableHeaderCell scope="col">{t("local-llm.model-detail.tests.col.result")}</TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {testsDesc.map((item, i) => (
                <TableRow key={`${item.ts}-${i}`}>
                  <TableCell>
                    <Text as="span" type="code" color="secondary" hasTabularNumbers>
                      {stamp(item.ts)}
                    </Text>
                  </TableCell>
                  <TableCell align="end">
                    <Text
                      as="span"
                      type="code"
                      hasTabularNumbers
                      title={t("local-llm.model-detail.tests.total-title", { value: fmtMs(item.latency_ms) })}
                    >
                      {fmtMs(item.ttft_ms)}
                    </Text>
                  </TableCell>
                  <TableCell align="end">
                    <Text as="span" type="code" hasTabularNumbers>
                      {item.tok_s == null ? "—" : Math.round(item.tok_s)}
                    </Text>
                  </TableCell>
                  <TableCell align="end">
                    <Text as="span" type="code" hasTabularNumbers>
                      {item.completion_tokens ?? 0}
                    </Text>
                  </TableCell>
                  <TableCell>
                    <Badge tier="chip" variant={item.ok ? "green" : "red"}>
                      {item.ok ? t("local-llm.model-detail.tests.ok") : t("local-llm.model-detail.tests.fail")}
                    </Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Stack>
      )}
    </Card>
  );
}
