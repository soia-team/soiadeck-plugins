import { useRef, useState } from "react";
import { ErrorCodeNotice } from "@soiadeck/error-view-ts";
import {
  Badge,
  Banner,
  Card,
  CardHead,
  EmptyState,
  HStack,
  SdCheck,
  Skeleton,
  Stack,
  StatGrid,
  StatTile,
  Text,
  VStack,
  formatDuration,
} from "@soiadeck/ui-system-ts";
import type { Locale } from "@soiadeck/i18n-ts";
import type { PluginT } from "../../i18n";
import {
  DAY_CELL_STYLE,
  DAY_LEVEL,
  LEGEND_ORDER,
  dayLabel,
  pct,
  type FitCardView,
  type KpiStatItem,
} from "./model-detail-format";
import { modelDetailStyles as s } from "./model-detail.stylex";
import type { DailyCell } from "./types";

export function ModelDetailStatsSection({
  kpiItems,
  fitCard,
  loading,
  hasDetail,
  histNotice,
  historyError,
  t,
}: {
  kpiItems: KpiStatItem[];
  fitCard: FitCardView;
  loading: boolean;
  hasDetail: boolean;
  histNotice: string | null;
  historyError: unknown;
  t: PluginT;
}) {
  return (
    <VStack gap={3} minWidthZero>
      <StatGrid variant="strip" data-testid="model-detail-kpi-strip">
        {kpiItems.map((item) => (
          <StatTile
            key={item.id}
            shape="strip"
            label={item.label}
            value={item.value}
            unit={item.unit}
            unitInline
            valueTone={item.valueTone}
            hint={item.hint}
            isLoading={loading && !hasDetail}
            data-testid={`model-detail-kpi-${item.id}`}
          />
        ))}
        <VStack gap={0} xstyle={[s.fitCell, fitCard.cellStyle]} data-testid="model-detail-kpi-fit">
          <HStack align="center" gap={2} wrap="wrap">
            <Badge tier="chip" variant={fitCard.badgeVariant} data-testid="model-detail-fit-badge">
              {fitCard.badgeLabel}
            </Badge>
          </HStack>
          <Text type="supporting" color="secondary" xstyle={s.fitNote} data-testid="model-detail-fit-note">
            {loading && !hasDetail ? <Skeleton w="85%" h={14} /> : fitCard.note}
          </Text>
        </VStack>
      </StatGrid>
      <Text
        as="div"
        type="supporting"
        color="secondary"
        xstyle={s.kpiScrollHint}
        data-testid="model-detail-kpi-scroll-hint"
      >
        {t("local-llm.model-detail.kpi.scroll-hint")}
      </Text>
      {histNotice && (
        <Banner
          tier="note"
          status="warning"
          title={t("local-llm.model-detail.history.notice", { reason: histNotice })}
        />
      )}
      {historyError ? <ErrorCodeNotice error={historyError} /> : null}
    </VStack>
  );
}

export function ModelDetailAvailabilityCard({
  daily,
  heatmapDays,
  ranDays,
  judgedDays,
  okDays,
  untestedDays,
  histNotice,
  loading,
  locale,
  t,
}: {
  daily: DailyCell[];
  heatmapDays: DailyCell[];
  ranDays: number;
  judgedDays: number;
  okDays: number;
  untestedDays: number;
  histNotice: string | null;
  loading: boolean;
  locale: Locale;
  t: PluginT;
}) {
  const [hoverDay, setHoverDay] = useState<{ d: DailyCell; x: number; width: number } | null>(null);
  const upRef = useRef<HTMLDivElement | null>(null);

  function showPopoverForCell(d: DailyCell, cellEl: HTMLElement) {
    const box = upRef.current?.getBoundingClientRect();
    const cell = cellEl.getBoundingClientRect();
    if (!box) return;
    setHoverDay({ d, x: cell.left - box.left + cell.width / 2, width: box.width });
  }

  return (
    <Card xstyle={s.availabilityCard} data-testid="model-detail-availability-card">
      <CardHead
        icon={SdCheck}
        title={t("local-llm.model-detail.availability.title")}
        sub={
          histNotice ? t("local-llm.model-detail.history.unavailable") : t("local-llm.detail.availability.five-weeks")
        }
      />
      {histNotice ? (
        <Banner tier="note" status="warning" title={histNotice} />
      ) : loading ? (
        <Skeleton w="100%" h={180} r={10} />
      ) : heatmapDays.length === 0 ? (
        <EmptyState
          isCompact
          icon={<SdCheck size={20} />}
          title={t("local-llm.model-detail.availability.no-runs")}
          data-testid="model-detail-availability-empty"
        />
      ) : (
        <VStack gap={2} minWidthZero>
          <VStack gap={0} ref={upRef} onMouseLeave={() => setHoverDay(null)} xstyle={s.heatmapWrap}>
            <Stack
              role="group"
              aria-label={t("local-llm.model-detail.availability.aria", {
                days: daily.length,
                ran: ranDays,
                ok: okDays,
              })}
              xstyle={s.heatmapGrid}
              data-testid="model-detail-availability-matrix"
            >
              {heatmapDays.map((d) => {
                const levelText = DAY_LEVEL[d.level] ? t(DAY_LEVEL[d.level].labelKey) : d.level;
                return (
                  <Stack
                    as="button"
                    key={d.day}
                    tabIndex={0}
                    aria-label={`${dayLabel(d.day)} · ${levelText}`}
                    xstyle={[s.heatmapCell, DAY_CELL_STYLE[d.level]]}
                    data-testid="model-detail-availability-cell"
                    data-level={d.level}
                    onMouseEnter={(e) => showPopoverForCell(d, e.currentTarget)}
                    onFocus={(e) => showPopoverForCell(d, e.currentTarget)}
                    onBlur={() => setHoverDay(null)}
                  />
                );
              })}
            </Stack>
            {hoverDay && (
              <Card
                padded={false}
                xstyle={[s.dayPop, s.popAt(Math.min(Math.max(hoverDay.x, 76), Math.max(76, hoverDay.width - 76)))]}
                data-testid="model-detail-availability-popover"
              >
                <VStack gap={1} xstyle={s.dayPopInner}>
                  <Text type="supporting" weight="semibold">
                    {dayLabel(hoverDay.d.day)}
                  </Text>
                  <HStack gap={1.5} align="center">
                    <Stack as="i" xstyle={[s.dayPopSwatch, DAY_LEVEL[hoverDay.d.level]?.swatch ?? s.swatchNone]} />
                    <Text as="span" type="supporting" color="secondary">
                      {DAY_LEVEL[hoverDay.d.level] ? t(DAY_LEVEL[hoverDay.d.level].labelKey) : hoverDay.d.level}
                    </Text>
                    <Text as="span" type="supporting" weight="semibold" hasTabularNumbers xstyle={s.dayPopVal}>
                      {hoverDay.d.ran_s ? formatDuration(hoverDay.d.ran_s, { locale }) : "—"}
                    </Text>
                  </HStack>
                  <Text type="supporting" color="secondary">
                    {hoverDay.d.tests
                      ? t("local-llm.model-detail.day-pop.tests", { count: hoverDay.d.tests }) +
                        (hoverDay.d.fail ? t("local-llm.model-detail.day-pop.fail", { count: hoverDay.d.fail }) : "") +
                        (hoverDay.d.slow ? t("local-llm.model-detail.day-pop.slow", { count: hoverDay.d.slow }) : "")
                      : hoverDay.d.ran_s
                        ? t("local-llm.model-detail.day-pop.not-tested")
                        : t("local-llm.model-detail.day-pop.not-run")}
                  </Text>
                </VStack>
              </Card>
            )}
          </VStack>
          <HStack xstyle={s.legendGrid} data-testid="model-detail-availability-legend">
            {LEGEND_ORDER.map((lvl) => (
              <HStack key={lvl} as="span" xstyle={s.legendItem}>
                <Stack as="i" xstyle={[s.legendSwatch, DAY_LEVEL[lvl].swatch]} />
                <Text as="span" type="supporting" color="secondary">
                  {t(DAY_LEVEL[lvl].labelKey)}
                </Text>
              </HStack>
            ))}
          </HStack>
          <Text type="supporting" color="secondary">
            {!ranDays
              ? t("local-llm.model-detail.availability.no-runs")
              : judgedDays
                ? t("local-llm.model-detail.availability.summary", {
                    ran: ranDays,
                    judged: judgedDays,
                    pct: pct(okDays, judgedDays),
                  })
                : t("local-llm.model-detail.availability.untested", { ran: ranDays })}
          </Text>
          {untestedDays > 0 && (
            <Text type="supporting" color="secondary">
              {t("local-llm.model-detail.availability.legend", { days: untestedDays })}
            </Text>
          )}
        </VStack>
      )}
    </Card>
  );
}
