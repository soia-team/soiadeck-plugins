import {
  Card,
  CopyValue,
  FilterChip,
  Grid,
  HStack,
  MetadataList,
  MetadataListItem,
  StackItem,
  StatGrid,
  StatTile,
  Text,
  formatBytes,
  type LogLevel,
} from "@soiadeck/ui-system-ts";
import type { LogMeta } from "./api";
import { LEVEL_BARS, pct, stamp, whyOf } from "./log-parser";
import type { SessionStats, TFunction } from "./log-parser";
import { logsStyles } from "./logs.stylex";

const CHIP_TO_VIEWER_LEVEL: Record<string, LogLevel | undefined> = {
  err: "error",
  warn: "warn",
  info: "info",
  debug: "debug",
};

export interface LogsLevelBarProps {
  hiddenLevels: readonly LogLevel[];
  onToggleLevel: (level: LogLevel) => void;
  onResetLevels: () => void;
  totalCount: number;
  counts: Record<string, number>;
  t: TFunction;
}

export function LogsLevelBar({ hiddenLevels, onToggleLevel, onResetLevels, totalCount, counts, t }: LogsLevelBarProps) {
  const allShown = hiddenLevels.length === 0;
  return (
    <HStack xstyle={logsStyles.levels} data-testid="logs-levels">
      <FilterChip variant="pill" selected={allShown} onClick={onResetLevels} data-testid="logs-level-all">
        {t("local-llm.logs.levels.all")}{" "}
        <Text type="inherit" color="primary" weight="bold" xstyle={[logsStyles.num, logsStyles.chipCount]}>
          {totalCount}
        </Text>
      </FilterChip>
      {LEVEL_BARS.map(([k, labelKey, color, whyKey]) => {
        const viewerLevel = CHIP_TO_VIEWER_LEVEL[k];
        if (!viewerLevel || counts[k] <= 0) return null;
        const selected = !hiddenLevels.includes(viewerLevel);
        return (
          <FilterChip
            key={k}
            variant="pill"
            selected={selected}
            title={`${t(whyKey)}\n${t("local-llm.logs.dist.tip-read", {
              count: counts[k],
              pct: pct(counts[k], totalCount),
            })}`}
            onClick={() => onToggleLevel(viewerLevel)}
            data-testid={`logs-level-${k}`}
          >
            <StackItem as="span" xstyle={[logsStyles.levelSwatch, logsStyles.swatchAt(color)]} />
            {t(labelKey)}{" "}
            <Text
              type="inherit"
              color={selected ? "primary" : "secondary"}
              weight="bold"
              xstyle={[logsStyles.num, logsStyles.chipCount]}
            >
              {counts[k]}
            </Text>
          </FilterChip>
        );
      })}
    </HStack>
  );
}

interface LogFileMetaCardProps {
  name: string;
  path: string;
  meta: LogMeta | null;
  lines: number;
  searchedCount: number;
  readBytes: number;
  firstTs: string;
  locale: string;
  onCopyFailed: (value: string) => void;
  t: TFunction;
}

function LogFileMetaCard({
  name,
  path,
  meta,
  lines,
  searchedCount,
  readBytes,
  firstTs,
  locale,
  onCopyFailed,
  t,
}: LogFileMetaCardProps) {
  return (
    <Card icon="list" title={t("local-llm.logs.side.files")} xstyle={logsStyles.sideCard}>
      <MetadataList tier="rows">
        <MetadataListItem label={t("local-llm.logs.side.file")}>{name || "–"}</MetadataListItem>
        <MetadataListItem label={t("local-llm.logs.side.path")}>
          {path ? (
            <CopyValue
              value={path}
              xstyle={logsStyles.sidePathCopy}
              labels={{ copy: t("local-llm.logs.action.copy-path"), copied: t("local-llm.logs.tip.copied") }}
              onCopyFailed={onCopyFailed}
            />
          ) : (
            "–"
          )}
        </MetadataListItem>
        <MetadataListItem label={t("local-llm.logs.side.total")}>
          {meta?.size_bytes != null ? (
            <>
              {formatBytes(meta.size_bytes, { locale })}
              {meta.rotated_bytes > 0 && (
                <>
                  {" "}
                  <Text color="disabled">
                    {t("local-llm.logs.side.rotated", { size: formatBytes(meta.rotated_bytes, { locale }) })}
                  </Text>
                </>
              )}
            </>
          ) : (
            t("local-llm.logs.side.unreadable")
          )}
        </MetadataListItem>
        <MetadataListItem label={t("local-llm.logs.side.mtime")}>
          {meta?.mtime ? stamp(meta.mtime) : "–"}
        </MetadataListItem>
        <MetadataListItem label={t("local-llm.logs.side.read")}>
          {t("local-llm.logs.side.read-value", {
            lines,
            rows: searchedCount,
            size: formatBytes(readBytes, { locale }),
          })}
        </MetadataListItem>
        <MetadataListItem label={t("local-llm.logs.side.start")}>
          {firstTs ? <Text type="code">{firstTs}</Text> : t("local-llm.logs.side.no-timestamp")}
        </MetadataListItem>
      </MetadataList>
      <Text as="div" display="block" type="supporting" color="disabled" xstyle={logsStyles.note}>
        {meta?.rotated?.length ? (
          <>
            {t("local-llm.logs.rotate.lead")}{" "}
            <Text type="inherit" color="primary" weight="bold" xstyle={logsStyles.num}>
              {meta.rotated.length}
            </Text>{" "}
            {t("local-llm.logs.rotate.tail", {
              names:
                meta.rotated
                  .slice(0, 3)
                  .map((f) => f.name)
                  .join(t("local-llm.common.list-separator")) + (meta.rotated.length > 3 ? " …" : ""),
              size: formatBytes(meta.rotated_bytes, { locale }),
            })}
          </>
        ) : (
          <>{t("local-llm.logs.rotate.none")}</>
        )}{" "}
        <Text type="inherit" color="primary" weight="bold">
          {t("local-llm.logs.rotate.strong")}
        </Text>
        {t("local-llm.logs.rotate.note")}
      </Text>
    </Card>
  );
}

function LogLevelStatsCard({ counts, t }: { counts: Record<string, number>; t: TFunction }) {
  return (
    <Card
      icon="chart"
      title={t("local-llm.logs.stats.title")}
      extra={t("local-llm.logs.stats.extra")}
      xstyle={logsStyles.sideCard}
    >
      <StackItem xstyle={logsStyles.statsGap}>
        <StatGrid columns={2} foldTo={2} data-testid="logs-stats-levels">
          <Text as="div" display="block" title={whyOf("err", t)}>
            <StatTile
              label={t("local-llm.logs.stats.errors")}
              value={counts.err}
              tone={counts.err > 0 ? "error" : "neutral"}
              icon="error"
              data-testid="logs-stat-errors"
            />
          </Text>
          <Text as="div" display="block" title={whyOf("warn", t)}>
            <StatTile
              label={t("local-llm.logs.stats.warnings")}
              value={counts.warn}
              tone={counts.warn > 0 ? "warning" : "neutral"}
              icon="warning"
              data-testid="logs-stat-warnings"
            />
          </Text>
        </StatGrid>
      </StackItem>
      <MetadataList tier="rows">
        <MetadataListItem label={t("local-llm.logs.stats.info")}>
          <Text title={whyOf("info", t)}>{counts.info}</Text>
        </MetadataListItem>
        <MetadataListItem label={t("local-llm.logs.stats.debug")}>
          <Text title={whyOf("debug", t)}>{counts.debug}</Text>
        </MetadataListItem>
        <MetadataListItem label={t("local-llm.logs.stats.plain")}>
          <Text title={whyOf("plain", t)}>{counts.plain}</Text>
        </MetadataListItem>
      </MetadataList>
      <Text as="div" display="block" type="supporting" color="disabled" xstyle={logsStyles.note}>
        {t("local-llm.logs.stats.note-lead")}
        <Text type="inherit" color="primary" weight="bold">
          {t("local-llm.logs.stats.note-strong")}
        </Text>
        {t("local-llm.logs.stats.note-tail")}
      </Text>
    </Card>
  );
}

function LogSessionStatsCard({ sess, t }: { sess: SessionStats; t: TFunction }) {
  return (
    <Card
      icon="pulse"
      title={t("local-llm.logs.session.title")}
      extra={t("local-llm.logs.session.extra")}
      xstyle={logsStyles.sideCard}
    >
      <StackItem xstyle={logsStyles.statsGap}>
        <StatGrid columns={2} foldTo={2} data-testid="logs-stats-session">
          <StatTile
            label={t("local-llm.logs.session.requests")}
            value={sess.requests || undefined}
            data-testid="logs-stat-requests"
          />
          <StatTile
            label={t("local-llm.logs.session.failures")}
            value={sess.requests ? sess.fail : undefined}
            tone={sess.fail > 0 ? "error" : "neutral"}
            icon="error"
            data-testid="logs-stat-failures"
          />
        </StatGrid>
      </StackItem>
      <MetadataList tier="rows">
        {[
          {
            k: t("local-llm.logs.session.avg-throughput"),
            v: sess.tok == null ? "—" : `${sess.tok.toFixed(1)} tok/s`,
          },
          {
            k: t("local-llm.logs.session.avg-per-call"),
            v: sess.secs == null ? "—" : `${sess.secs.toFixed(1)} s`,
          },
          ...(sess.accept == null
            ? []
            : [{ k: t("local-llm.logs.session.accept-rate"), v: `${sess.accept.toFixed(1)}%` }]),
        ].map((it) => (
          <MetadataListItem key={it.k} label={it.k}>
            {it.v}
          </MetadataListItem>
        ))}
      </MetadataList>
      <Text as="div" display="block" type="supporting" color="disabled" xstyle={logsStyles.note}>
        {sess.requests || sess.tokN ? (
          <>
            {t("local-llm.logs.session.parsed-lead", { tok: sess.tokN, secs: sess.secN })}
            {sess.unknown > 0 && (
              <>
                {" "}
                {t("local-llm.logs.session.unparsed-lead")}{" "}
                <Text type="inherit" color="primary" weight="bold">
                  {sess.unknown}
                </Text>{" "}
                {t("local-llm.logs.session.unparsed-tail")}
              </>
            )}
          </>
        ) : (
          <>
            {t("local-llm.logs.session.no-metric")}
            {sess.unknown > 0 && <> {t("local-llm.logs.session.unknown-lines", { count: sess.unknown })}</>}
          </>
        )}
      </Text>
    </Card>
  );
}

function LogDistributionCard({
  searchedCount,
  counts,
  t,
}: {
  searchedCount: number;
  counts: Record<string, number>;
  t: TFunction;
}) {
  return (
    <Card
      icon="pulse"
      title={t("local-llm.logs.dist.title")}
      extra={t("local-llm.logs.dist.extra")}
      xstyle={logsStyles.sideCard}
    >
      {searchedCount > 0 ? (
        <HStack
          xstyle={logsStyles.bar}
          role="img"
          aria-label={t("local-llm.logs.dist.aria", {
            err: counts.err,
            warn: counts.warn,
            info: counts.info,
            debug: counts.debug,
            plain: counts.plain,
          })}
        >
          {LEVEL_BARS.map(
            ([k, , color, whyKey]) =>
              counts[k] > 0 && (
                <Text
                  key={k}
                  xstyle={[logsStyles.barSegment, logsStyles.barAt(counts[k], color)]}
                  title={`${t(whyKey)}\n${t("local-llm.logs.dist.tip", {
                    count: counts[k],
                    pct: pct(counts[k], searchedCount),
                  })}`}
                >
                  {null}
                </Text>
              ),
          )}
          <Text as="div" display="block" type="supporting" color="disabled" xstyle={logsStyles.legend}>
            {LEVEL_BARS.map(
              ([k, labelKey, color, whyKey]) =>
                counts[k] > 0 && (
                  <Text
                    key={k}
                    xstyle={logsStyles.legendItem}
                    title={`${t(whyKey)}\n${t("local-llm.logs.dist.tip", {
                      count: counts[k],
                      pct: pct(counts[k], searchedCount),
                    })}`}
                  >
                    <StackItem as="i" xstyle={[logsStyles.legendDot, logsStyles.dotAt(color)]} />
                    {t(labelKey)}{" "}
                    <Text type="inherit" color="primary" weight="bold" xstyle={logsStyles.num}>
                      {counts[k]}
                    </Text>
                  </Text>
                ),
            )}
          </Text>
        </HStack>
      ) : (
        <Text as="div" display="block" type="supporting" color="disabled" xstyle={logsStyles.note}>
          {t("local-llm.logs.dist.empty")}
        </Text>
      )}
    </Card>
  );
}

export interface LogsSummaryBarProps {
  name: string;
  path: string;
  meta: LogMeta | null;
  lines: number;
  searchedCount: number;
  readBytes: number;
  firstTs: string;
  locale: string;
  counts: Record<string, number>;
  sess: SessionStats;
  onCopyFailed: (value: string) => void;
  t: TFunction;
}

export function LogsSummaryBar({
  name,
  path,
  meta,
  lines,
  searchedCount,
  readBytes,
  firstTs,
  locale,
  counts,
  sess,
  onCopyFailed,
  t,
}: LogsSummaryBarProps) {
  return (
    <Grid xstyle={logsStyles.sideGrid} data-testid="logs-side">
      <LogFileMetaCard
        name={name}
        path={path}
        meta={meta}
        lines={lines}
        searchedCount={searchedCount}
        readBytes={readBytes}
        firstTs={firstTs}
        locale={locale}
        onCopyFailed={onCopyFailed}
        t={t}
      />
      <LogLevelStatsCard counts={counts} t={t} />
      <LogSessionStatsCard sess={sess} t={t} />
      <LogDistributionCard searchedCount={searchedCount} counts={counts} t={t} />
    </Grid>
  );
}
