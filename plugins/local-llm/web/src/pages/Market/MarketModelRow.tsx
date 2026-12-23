import {
  Badge,
  Button,
  Grid,
  HStack,
  IconButton,
  SdChevronRight,
  SdExternal,
  Skeleton,
  Text,
  Tooltip,
  VStack,
} from "@soiadeck/ui-system-ts";
import type { Locale } from "@soiadeck/i18n-ts";
import type { PluginT } from "../../i18n";
import type { MarketFitPoint, MarketModel, MarketTask } from "../../types/dto";
import { FitBadge, TaskCell } from "./Parts";
import { marketStyles as s } from "./market.stylex";
import {
  type MarketModelWithAccess,
  fmtCount,
  fmtShortDate,
  formatQuantFmt,
  openUpstream,
  pageUrl,
  pointAt,
  sizeText,
} from "./model";

export function MarketTableHeader({ t }: { t: PluginT }) {
  return (
    <Grid xstyle={s.tableHead} role="row" data-testid="market-table-header">
      <Text type="supporting" weight="medium" color="secondary">
        {t("local-llm.market.col.model")}
      </Text>
      <Text type="supporting" weight="medium" color="secondary">
        {t("local-llm.market.row.size")}
      </Text>
      <Text type="supporting" weight="medium" color="secondary">
        {t("local-llm.market.row.format")}
      </Text>
      <Text type="supporting" weight="medium" color="secondary">
        {t("local-llm.market.col.heat")}
      </Text>
      <Text type="supporting" weight="medium" color="secondary">
        {t("local-llm.market.col.machine")}
      </Text>
      <Text type="supporting" weight="medium" color="secondary">
        {t("local-llm.market.col.task")}
      </Text>
    </Grid>
  );
}

export function MarketListSkeleton() {
  return (
    <>
      {[0, 1, 2, 3, 4, 5].map((i) => (
        <Grid key={i} xstyle={s.tableRow} data-testid="market-skeleton-row">
          <VStack gap={1.5} xstyle={s.cell}>
            <Skeleton w={230} h={14} />
            <Skeleton w={120} h={16} />
          </VStack>
          <VStack gap={0} xstyle={s.midCell}>
            <Skeleton w={48} h={14} />
          </VStack>
          <VStack gap={0} xstyle={s.midCell}>
            <Skeleton w={82} h={14} />
          </VStack>
          <VStack gap={1} xstyle={s.midCell}>
            <Skeleton w={92} h={12} />
            <Skeleton w={70} h={12} />
          </VStack>
          <VStack gap={1} xstyle={s.midCell}>
            <Skeleton w={88} h={20} r={7} />
            <Skeleton w={62} h={12} />
          </VStack>
          <HStack gap={1.5} xstyle={s.taskCell}>
            <Skeleton w={64} h={28} r={8} />
            <Skeleton w={28} h={28} r={8} />
          </HStack>
        </Grid>
      ))}
    </>
  );
}

export function MarketModelRow({
  m,
  engineReady,
  taskOf,
  curves,
  ctx,
  onInstall,
  onRetry,
  onCancel,
  onUninstall,
  onOpenDetail,
  locale,
  t,
}: {
  m: MarketModelWithAccess;
  engineReady: (name: string) => boolean;
  taskOf: (id: string) => MarketTask | undefined;
  curves: Map<string, MarketFitPoint[] | null>;
  ctx: number;
  onInstall: (m: MarketModel) => void;
  onRetry: (task: MarketTask) => void;
  onCancel: (task: MarketTask) => void;
  onUninstall: (m: MarketModel) => void;
  onOpenDetail: (m: MarketModel) => void;
  locale: Locale;
  t: PluginT;
}) {
  const sources = Array.isArray(m.sources) ? m.sources : [];
  const engines = Array.isArray(m.engines) ? m.engines : [];
  const primarySource = sources.includes("hf") ? "hf" : (sources[0] ?? "hf");
  const { quant, fmt } = formatQuantFmt(m);
  const shortDate = fmtShortDate(m.last_modified, locale);
  const curve = curves.get(m.id) ?? null;
  const activeFitLabel = curve && curve.length ? pointAt(curve, ctx).fit : (m.machine_fit?.label ?? null);
  const missingEngine = engines.length && !engines.some((e) => engineReady(e)) ? engines[0] : null;

  return (
    <Grid xstyle={s.tableRow} data-testid="market-model-row" data-model-id={m.id}>
      <VStack gap={0} xstyle={s.cell}>
        <HStack xstyle={s.modelNameRow}>
          <Button variant="link" size="back" xstyle={s.modelIdBtn} onClick={() => onOpenDetail(m)} title={m.id}>
            {m.id}
          </Button>
          <Tooltip
            content={t("local-llm.market.row.open-upstream", {
              source: t(primarySource === "hf" ? "local-llm.source.hf" : "local-llm.source.ms"),
              id: m.id,
            })}
          >
            <IconButton
              size="xs"
              variant="ghost"
              icon={<SdExternal size={13} />}
              label={t("local-llm.market.row.open-upstream", {
                source: t(primarySource === "hf" ? "local-llm.source.hf" : "local-llm.source.ms"),
                id: m.id,
              })}
              onClick={() => openUpstream(pageUrl(primarySource, m.id))}
            />
          </Tooltip>
        </HStack>

        <HStack xstyle={s.badges}>
          {sources.map((source) => (
            <Badge key={source} tier="micro" variant={source === "hf" ? "orange" : "neutral"}>
              {t(source === "hf" ? "local-llm.market.source.badge.hf" : "local-llm.market.source.badge.ms")}
            </Badge>
          ))}
          {m.moe && (
            <Badge tier="micro" variant="neutral">
              {t("local-llm.market.row.moe")}
            </Badge>
          )}
          {m.gated && (
            <Badge tier="micro" variant="orange">
              {t("local-llm.market.row.gated-label")}
            </Badge>
          )}
          {m.private && (
            <Badge tier="micro" variant="orange">
              {t("local-llm.market.row.private-badge")}
            </Badge>
          )}
          {m.license === null && (
            <Badge tier="micro" variant="neutral" data-testid="market-row-license-unknown">
              {t("local-llm.market.row.license-unknown")}
            </Badge>
          )}
          {missingEngine && (
            <Badge tier="micro" variant="red">
              {t("local-llm.market.row.missing-engine", { engine: missingEngine })}
            </Badge>
          )}
        </HStack>
      </VStack>

      <VStack gap={0} xstyle={s.midCell}>
        <Text type="supporting" hasTabularNumbers>
          {sizeText(m, t, locale)}
        </Text>
      </VStack>

      <VStack gap={0} xstyle={s.midCell}>
        <Text type="supporting" family="mono">
          {quant && fmt ? (
            <>
              {quant}
              <Text as="span" type="supporting" color="secondary">
                {" · "}
              </Text>
              {fmt}
            </>
          ) : (
            (quant ?? fmt ?? "—")
          )}
        </Text>
      </VStack>

      <VStack gap={0.5} xstyle={s.midCell}>
        <Text type="supporting" color="secondary" hasTabularNumbers>
          {t("local-llm.market.row.downloads", { count: fmtCount(m.downloads) })}
          {m.likes != null ? ` · ${t("local-llm.market.row.likes", { count: fmtCount(m.likes) })}` : ""}
        </Text>
        <Text type="supporting" color="secondary">
          {shortDate
            ? t("local-llm.market.row.updated", { date: shortDate })
            : t("local-llm.market.row.updated-unknown")}
        </Text>
      </VStack>

      <VStack gap={0} xstyle={s.midCell}>
        <FitBadge fit={m.machine_fit} curve={curve} ctx={ctx} />
      </VStack>

      <HStack xstyle={s.taskCell}>
        <TaskCell
          m={m}
          t={taskOf(m.id)}
          fitLabel={activeFitLabel}
          onInstall={() => onInstall(m)}
          onRetry={onRetry}
          onCancel={onCancel}
          onUninstall={() => onUninstall(m)}
        />
        <Tooltip content={t("local-llm.market.row.detail-title")}>
          <IconButton
            size="ghost-ic"
            variant="ghost"
            icon={<SdChevronRight size={14} />}
            label={t("local-llm.market.row.detail")}
            onClick={() => onOpenDetail(m)}
          />
        </Tooltip>
      </HStack>
    </Grid>
  );
}
