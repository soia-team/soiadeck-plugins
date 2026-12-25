import { Button, Card, Divider, FilterChip, HStack, Select, Text, Token, VStack } from "@soiadeck/ui-system-ts";
import type { PluginT } from "../../i18n";
import type { MarketMachine, MarketSort, MarketSourceId, MarketTaskOption } from "../../types/dto";
import { marketStyles as s } from "./market.stylex";
import { DEFAULT_CTX, FIT_CHIPS, FMT_CHIPS, QUANT_CHIPS, SORT_OPTIONS, SOURCE_CHIPS, fmtCtx, tierHint } from "./model";

function MarketContextRow({
  ctxChips,
  ctx,
  setCtx,
  fits,
  fitLabel,
  t,
}: {
  ctxChips: Array<[number, string]>;
  ctx: number;
  setCtx: (v: number) => void;
  fits: string[];
  fitLabel: (label: string) => string;
  t: PluginT;
}) {
  const fitSummary = fits.map(fitLabel).join(t("local-llm.market.filtered.separator"));
  return (
    <HStack xstyle={s.filtRow} role="group" aria-label={t("local-llm.market.ctx.group")}>
      <HStack xstyle={s.filtGroup}>
        <Text type="supporting" weight="medium" color="secondary" flexNone>
          {t("local-llm.market.ctx.label")}
        </Text>
        {ctxChips.map(([v, label]) => (
          <FilterChip
            key={v}
            variant="pill"
            selected={ctx === v}
            onClick={() => setCtx(v)}
            title={t("local-llm.market.ctx.chip-title", { label })}
          >
            {label}
          </FilterChip>
        ))}
      </HStack>
      <Text type="supporting" color="secondary" xstyle={s.ctxNote}>
        {t("local-llm.market.ctx.note")}
      </Text>
      {fits.length > 0 && ctx !== DEFAULT_CTX && (
        <Text type="supporting" color="warning">
          {t("local-llm.market.ctx.warn", { fit: fitSummary, ctx: fmtCtx(DEFAULT_CTX) })}
        </Text>
      )}
    </HStack>
  );
}

function MarketQuantFitSortRow({
  quants,
  toggleQuant,
  mach,
  fits,
  toggleFit,
  sort,
  setSort,
  t,
}: {
  quants: string[];
  toggleQuant: (bits: string) => void;
  mach: MarketMachine | null;
  fits: string[];
  toggleFit: (v: string) => void;
  sort: MarketSort;
  setSort: (v: MarketSort) => void;
  t: PluginT;
}) {
  return (
    <HStack xstyle={s.filtRow}>
      <HStack xstyle={s.filtGroup}>
        <Text type="supporting" weight="medium" color="secondary" flexNone>
          {t("local-llm.market.filter.quant")}
        </Text>
        {QUANT_CHIPS.map((bits) => {
          const active = quants.includes(bits);
          return (
            <FilterChip
              key={bits}
              variant="pill"
              selected={active}
              onClick={() => toggleQuant(bits)}
              data-testid={`market-filter-quant-${bits}`}
              title={
                active
                  ? t("local-llm.market.filter.clear-title")
                  : t("local-llm.market.filter.quant-only-title", {
                      label: t("local-llm.market.quant.bit", { bits }),
                    })
              }
            >
              {t("local-llm.market.quant.bit", { bits })}
            </FilterChip>
          );
        })}
      </HStack>

      <HStack xstyle={s.filtGroup}>
        <Text type="supporting" weight="medium" color="secondary" flexNone title={tierHint(mach, t)}>
          {t("local-llm.market.filter.fit")}
        </Text>
        {FIT_CHIPS.map(([v, label]) => {
          const active = fits.includes(v);
          return (
            <FilterChip
              key={v}
              variant="pill"
              selected={active}
              onClick={() => toggleFit(v)}
              data-testid={`market-filter-fit-${v}`}
              title={
                active
                  ? t("local-llm.market.filter.clear-title")
                  : t("local-llm.market.filter.fit-only-title", { label: t(label) })
              }
            >
              {t(label)}
            </FilterChip>
          );
        })}
      </HStack>

      <HStack xstyle={s.sortBox}>
        <Text type="supporting" weight="medium" color="secondary" flexNone>
          {t("local-llm.market.filter.sort")}
        </Text>
        <Select
          label={t("local-llm.market.sort.label")}
          isLabelHidden
          size="sm"
          options={SORT_OPTIONS.map(([value, label]) => ({ value, label: t(label) }))}
          value={sort}
          onChange={(value) => setSort(value as MarketSort)}
        />
      </HStack>
    </HStack>
  );
}

export function MarketFilters(props: {
  ctxChips: Array<[number, string]>;
  ctx: number;
  setCtx: (v: number) => void;
  fits: string[];
  fitLabel: (label: string) => string;
  src: "all" | MarketSourceId;
  setSrc: (v: "all" | MarketSourceId) => void;
  fmt: "all" | "mlx" | "gguf";
  setFmt: (v: "all" | "mlx" | "gguf") => void;
  taskOpts: MarketTaskOption[];
  shownTasks: Array<MarketTaskOption & { label: string }>;
  tasks: string[];
  toggleTask: (slug: string) => void;
  hiddenTaskCount: number;
  taskMore: boolean;
  toggleTaskMore: () => void;
  quants: string[];
  toggleQuant: (bits: string) => void;
  mach: MarketMachine | null;
  toggleFit: (v: string) => void;
  sort: MarketSort;
  setSort: (v: MarketSort) => void;
  activeFilters: Array<[string, string, () => void]>;
  clearFilters: () => void;
  t: PluginT;
}) {
  const {
    ctxChips,
    ctx,
    setCtx,
    fits,
    fitLabel,
    src,
    setSrc,
    fmt,
    setFmt,
    taskOpts,
    shownTasks,
    tasks,
    toggleTask,
    hiddenTaskCount,
    taskMore,
    toggleTaskMore,
    quants,
    toggleQuant,
    mach,
    toggleFit,
    sort,
    setSort,
    activeFilters,
    clearFilters,
    t,
  } = props;

  return (
    <Card variant="solid" padded={false} xstyle={s.filtCard} data-testid="market-filters-card">
      <VStack gap={2.5}>
        <MarketContextRow ctxChips={ctxChips} ctx={ctx} setCtx={setCtx} fits={fits} fitLabel={fitLabel} t={t} />

        <HStack xstyle={s.filtRow}>
          <HStack xstyle={s.filtGroup}>
            <Text type="supporting" weight="medium" color="secondary" flexNone>
              {t("local-llm.market.dim.source")}
            </Text>
            {SOURCE_CHIPS.map(([id, label]) => (
              <FilterChip key={id} variant="pill" selected={src === id} onClick={() => setSrc(id)}>
                {t(label)}
              </FilterChip>
            ))}
          </HStack>
          <HStack xstyle={s.filtGroup}>
            <Text type="supporting" weight="medium" color="secondary" flexNone>
              {t("local-llm.market.dim.format")}
            </Text>
            {(mach?.is_apple_silicon === false ? FMT_CHIPS.filter(([id]) => id !== "mlx") : FMT_CHIPS).map(
              ([id, label]) => (
                <FilterChip
                  key={id}
                  variant="pill"
                  selected={fmt === id}
                  onClick={() => setFmt(id)}
                  data-testid={`market-filter-fmt-${id}`}
                >
                  {t(label)}
                </FilterChip>
              ),
            )}
          </HStack>
        </HStack>

        {taskOpts.length > 0 && (
          <HStack xstyle={s.filtRow}>
            <HStack xstyle={s.filtGroup}>
              <Text type="supporting" weight="medium" color="secondary" flexNone>
                {t("local-llm.market.filter.task")}
              </Text>
              {shownTasks.map((opt) => {
                const active = tasks.includes(opt.slug);
                return (
                  <FilterChip
                    key={opt.slug}
                    variant="pill"
                    selected={active}
                    onClick={() => toggleTask(opt.slug)}
                    data-testid={`market-filter-task-${opt.slug}`}
                    title={
                      active
                        ? t("local-llm.market.filter.task-clear-title", { slug: opt.slug })
                        : t("local-llm.market.filter.task-only-title", { label: opt.label, slug: opt.slug })
                    }
                  >
                    {opt.label}
                  </FilterChip>
                );
              })}
              {(hiddenTaskCount > 0 || taskMore) && (
                <FilterChip variant="pill" muted="ghost" onClick={toggleTaskMore}>
                  {taskMore
                    ? t("local-llm.market.filter.less")
                    : t("local-llm.market.filter.more", { count: hiddenTaskCount })}
                </FilterChip>
              )}
            </HStack>
          </HStack>
        )}

        <MarketQuantFitSortRow
          quants={quants}
          toggleQuant={toggleQuant}
          mach={mach}
          fits={fits}
          toggleFit={toggleFit}
          sort={sort}
          setSort={setSort}
          t={t}
        />

        {activeFilters.length > 0 && (
          <>
            <Divider lineStyle="dashed" />
            <HStack xstyle={s.activeRow} role="status" data-testid="market-active-filters">
              <Text type="supporting" color="secondary" flexNone>
                {t("local-llm.market.active.label")}
              </Text>
              {activeFilters.map(([dim, label, drop]) => (
                <Token
                  key={`${dim}:${label}`}
                  size="sm"
                  label={t("local-llm.market.active.token", { dim, label })}
                  description={t("local-llm.market.active.remove", { dim, label })}
                  onRemove={() => drop()}
                />
              ))}
              <Button
                variant="link"
                size="back"
                xstyle={s.clearLink}
                onClick={clearFilters}
                data-testid="market-filters-clear"
              >
                {t("local-llm.market.filter.clear")}
              </Button>
            </HStack>
          </>
        )}
      </VStack>
    </Card>
  );
}
