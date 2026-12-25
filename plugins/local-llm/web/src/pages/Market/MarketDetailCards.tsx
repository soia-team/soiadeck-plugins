import {
  Badge,
  Button,
  Card,
  CardHead,
  ContentBadge,
  Grid,
  HStack,
  SdDoc,
  SdGauge,
  SdLayers,
  SdModelLocal,
  Skeleton,
  Stack,
  StackItem,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
  Text,
  Tooltip,
  VStack,
  formatBytes,
} from "@soiadeck/ui-system-ts";
import { Readme } from "../../components/Readme";
import { usePluginMessages } from "../../i18n";
import type { MarketLocal, MarketModelFile, MarketQuantized } from "../../types/dto";
import { marketDetailStyles as s } from "../market-detail.stylex";
import { marketStyles as ms } from "./market.stylex";
import { fitBadgeVariant } from "./Parts";
import { BASIS_TEXT, FIT_LABEL_KEY, type MarketModelDetailWithAccess, fitInfo, fmtCtx, formatQuantFmt } from "./model";

export function MarketDetailSkeleton() {
  return (
    <VStack gap={4} data-testid="market-detail-skeleton">
      <Grid xstyle={s.r21}>
        <Card variant="solid" padded={false} contentXstyle={s.skelBody}>
          <VStack gap={2.5}>
            <Skeleton w={120} h={16} />
            <Skeleton w="100%" h={14} />
            <Skeleton w="92%" h={14} />
            <Skeleton w="84%" h={14} />
            <Skeleton w="68%" h={12} />
          </VStack>
        </Card>
        <Card variant="solid" padded={false} contentXstyle={s.skelBody}>
          <VStack gap={2.5}>
            <Skeleton w={100} h={16} />
            <Skeleton w="100%" h={14} />
            <Skeleton w="86%" h={14} />
            <Skeleton w="78%" h={14} />
          </VStack>
        </Card>
      </Grid>
      <Card variant="solid" padded={false} contentXstyle={s.skelBody}>
        <VStack gap={2}>
          <Skeleton w={130} h={16} />
          <Skeleton w="100%" h={14} />
          <Skeleton w="88%" h={14} />
        </VStack>
      </Card>
    </VStack>
  );
}

export function MarketDetailFitCard({
  det,
  ctx,
  onPick,
}: {
  det: MarketModelDetailWithAccess;
  ctx: number;
  onPick: (nextCtx: number) => void;
}) {
  const { t, locale } = usePluginMessages();
  const info = fitInfo(det.machine_fit, det);
  const fit = det.machine_fit;
  const sizeOnly = info.basis === "size-only";
  const hasCurve = Boolean(!sizeOnly && info.curve && info.curve.length > 0);
  const fitText = (label: string) => (FIT_LABEL_KEY[label] ? t(FIT_LABEL_KEY[label]) : label);

  const archText =
    info.arch &&
    info.arch.layers != null &&
    info.arch.kv_heads != null &&
    info.arch.k_len != null &&
    info.arch.v_len != null
      ? [
          info.arch.name || null,
          info.arch.k_len === info.arch.v_len
            ? t("local-llm.market.fit-panel.arch-dim", {
                layers: info.arch.layers,
                kv: info.arch.kv_heads,
                heads: info.arch.heads ?? "",
                dim: info.arch.k_len,
                ctx: fmtCtx(info.arch.ctx_max),
              })
            : t("local-llm.market.fit-panel.arch-kv", {
                layers: info.arch.layers,
                kv: info.arch.kv_heads,
                heads: info.arch.heads ?? "",
                k: info.arch.k_len,
                v: info.arch.v_len,
                ctx: fmtCtx(info.arch.ctx_max),
              }),
        ]
          .filter(Boolean)
          .join(" · ")
      : null;

  const footLeft = hasCurve
    ? info.maxCtx != null
      ? info.maxCtx > 0
        ? t("local-llm.market-detail.fit.max-ctx", {
            ctx: info.maxCtxHuman ?? fmtCtx(info.maxCtx),
          })
        : t("local-llm.market.fit-panel.over-limit")
      : (info.basisNote ??
        (info.basis && info.basis in BASIS_TEXT
          ? t(BASIS_TEXT[info.basis])
          : t("local-llm.market.fit-panel.basis-unknown")))
    : sizeOnly
      ? (info.basisNote ?? t(BASIS_TEXT["size-only"]))
      : t("local-llm.market.row.size-unknown");

  const footRight = archText ?? (info.basisNote && hasCurve ? info.basisNote : null);

  return (
    <Card
      variant="solid"
      padded={false}
      overflow="hidden"
      contentXstyle={s.flushContent}
      footerVariant="tfoot"
      footer={
        <HStack xstyle={s.tfootRow}>
          <Text type="supporting" color="secondary">
            {footLeft}
          </Text>
          {footRight && (
            <Text type="supporting" family="mono" color="secondary">
              {footRight}
            </Text>
          )}
        </HStack>
      }
      data-testid="market-detail-fit-card"
    >
      <CardHead density="flush" icon={SdGauge} title={t("local-llm.market.fit-panel.title")} />
      <Stack xstyle={s.fitScroll}>
        <Table density="compact" dividers="rows" textOverflow="wrap" phoneLayout="table" hasHover={hasCurve}>
          <TableHeader>
            <TableRow isHeaderRow>
              <TableHeaderCell scope="col">{t("local-llm.market.fit-panel.col.ctx")}</TableHeaderCell>
              <TableHeaderCell scope="col" xstyle={ms.fitNum}>
                {t("local-llm.market.fit-panel.col.need")}
              </TableHeaderCell>
              <TableHeaderCell scope="col" xstyle={ms.fitNum}>
                {info.limitHuman
                  ? t("local-llm.market.fit-panel.col.limit-with", { limit: info.limitHuman })
                  : t("local-llm.market.fit-panel.col.limit")}
              </TableHeaderCell>
              <TableHeaderCell scope="col">{t("local-llm.market.fit-panel.col.tier")}</TableHeaderCell>
            </TableRow>
          </TableHeader>
          <TableBody>
            {hasCurve && info.curve ? (
              info.curve.map((p) => {
                const on = p.ctx === ctx;
                return (
                  <TableRow key={p.ctx} onClick={() => onPick(p.ctx)} xstyle={on ? [ms.fitRowOn] : []}>
                    <TableCell>
                      <HStack gap={1.5} vAlign="center">
                        <Tooltip content={t("local-llm.market.fit-panel.row-title", { ctx: p.label || fmtCtx(p.ctx) })}>
                          <Text as="span" family="mono" type="supporting">
                            {p.label || fmtCtx(p.ctx)}
                          </Text>
                        </Tooltip>
                        {p.model_max && (
                          <ContentBadge variant="neutral" label={t("local-llm.market.fit-panel.model-max")} />
                        )}
                      </HStack>
                    </TableCell>
                    <TableCell xstyle={ms.fitNum}>
                      <Text as="span" family="mono" type="supporting" hasTabularNumbers>
                        {p.need_human || (p.need_bytes ? formatBytes(p.need_bytes, { locale, style: "compact" }) : "—")}
                      </Text>
                    </TableCell>
                    <TableCell xstyle={ms.fitNum}>
                      <Text as="span" family="mono" type="supporting" hasTabularNumbers>
                        {p.pct == null ? "—" : `${p.pct}%`}
                      </Text>
                    </TableCell>
                    <TableCell>
                      <Badge tier="chip" variant={fitBadgeVariant(p.fit)}>
                        {fitText(p.fit)}
                      </Badge>
                    </TableCell>
                  </TableRow>
                );
              })
            ) : (
              <TableRow>
                <TableCell colSpan={4}>
                  <VStack gap={1} xstyle={s.fitEmptyCell}>
                    <HStack gap={2} vAlign="center" wrap="wrap">
                      <Text type="supporting" color="secondary">
                        {sizeOnly
                          ? t("local-llm.market.fit-panel.size-only-why")
                          : t("local-llm.market-detail.fit.unknown-body")}
                      </Text>
                      {fit && (
                        <Badge tier="chip" variant={fitBadgeVariant(fit.label)}>
                          {fitText(fit.label)}
                          {fit.pct == null ? "" : ` · ${fit.pct}%`}
                        </Badge>
                      )}
                    </HStack>
                  </VStack>
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      </Stack>
    </Card>
  );
}

export function MarketDetailFilesCard({ files }: { files: MarketModelFile[] }) {
  const { t, locale } = usePluginMessages();
  return (
    <Card
      variant="solid"
      padded={false}
      overflow="hidden"
      contentXstyle={s.flushContent}
      data-testid="market-detail-files-card"
    >
      <CardHead
        density="flush"
        icon={SdDoc}
        title={t("local-llm.market-detail.files.title", { count: files.length })}
      />
      {files.length === 0 ? (
        <VStack xstyle={s.localBody}>
          <Text type="supporting" color="secondary">
            {t("local-llm.market-detail.files.empty")}
          </Text>
        </VStack>
      ) : (
        <Stack isScrollable xstyle={s.filesScroll}>
          {files.map((f, index) => (
            <HStack key={f.name} divider={index < files.length - 1 ? "bottom" : undefined} xstyle={s.svrRow}>
              <Text as="span" family="mono" type="supporting" xstyle={s.svrMain} title={f.name}>
                {f.name}
              </Text>
              <Text as="span" family="mono" type="supporting" color="secondary" hasTabularNumbers flexNone>
                {f.human ??
                  (f.size != null ? formatBytes(f.size, { locale, style: "compact" }) : t("local-llm.market.unknown"))}
              </Text>
            </HStack>
          ))}
        </Stack>
      )}
    </Card>
  );
}

export function MarketDetailLocalCard({ local }: { local: MarketLocal }) {
  const { t, locale } = usePluginMessages();
  const localSize =
    local.size_human ??
    (local.size_bytes != null
      ? formatBytes(local.size_bytes, { locale, style: "compact" })
      : t("local-llm.market-detail.local.size-unknown"));
  return (
    <Card
      variant="solid"
      padded={false}
      overflow="hidden"
      contentXstyle={s.flushContent}
      data-testid="market-detail-local-card"
    >
      <CardHead density="flush" icon={SdModelLocal} title={t("local-llm.market-detail.local.title")} />
      <VStack gap={1} xstyle={s.localBody}>
        <Text as="p" type="code" xstyle={s.path} title={local.path ?? undefined}>
          {local.path ?? t("local-llm.market-detail.local.path-unknown")}
        </Text>
        <Text type="supporting" color="secondary">
          {t("local-llm.market-detail.local.meta", {
            size: localSize,
            files: local.files,
          })}
          {local.running ? ` ${t("local-llm.market-detail.local.running")}` : ""}
        </Text>
      </VStack>
    </Card>
  );
}

export function MarketDetailQuantizedCard({
  rows,
  noInstText,
  onOpenQuant,
  onInstallQuant,
}: {
  rows: MarketQuantized[];
  noInstText: string | undefined;
  onOpenQuant: (id: string) => void;
  onInstallQuant: (row: MarketQuantized) => void;
}) {
  const { t, locale } = usePluginMessages();
  return (
    <Card
      variant="solid"
      padded={false}
      overflow="hidden"
      contentXstyle={s.flushContent}
      data-testid="market-detail-quantized-card"
    >
      <CardHead
        density="flush"
        icon={SdLayers}
        title={t("local-llm.market-detail.quantized.title", { count: rows.length })}
        sub={t("local-llm.market-detail.quantized.sub")}
      />
      <Stack isScrollable xstyle={s.quantsScroll}>
        {rows.map((r, index) => {
          const { quant, fmt } = formatQuantFmt(r);
          const spec = [quant, fmt].filter(Boolean).join(" · ") || r.format;
          const fitText = r.machine_fit
            ? FIT_LABEL_KEY[r.machine_fit.label]
              ? t(FIT_LABEL_KEY[r.machine_fit.label])
              : r.machine_fit.label
            : null;
          const disabled = Boolean(noInstText) || r.installed;
          return (
            <HStack
              key={r.id}
              divider={index < rows.length - 1 ? "bottom" : undefined}
              xstyle={s.svrRow}
              data-testid="market-detail-quant-row"
            >
              <VStack gap={0.5} xstyle={s.svrMain}>
                <HStack gap={2} vAlign="center" wrap="wrap">
                  <Text as="span" type="supporting" weight="semibold" flexNone>
                    {spec}
                  </Text>
                  <Button
                    variant="link"
                    size="back"
                    xstyle={s.quantLink}
                    onClick={() => onOpenQuant(r.id)}
                    title={t("local-llm.market-detail.quantized.open-title", { id: r.id })}
                  >
                    {r.id}
                  </Button>
                </HStack>
              </VStack>
              <Text as="span" family="mono" type="supporting" color="secondary" hasTabularNumbers flexNone>
                {r.size_human ??
                  (r.size_bytes != null
                    ? formatBytes(r.size_bytes, { locale, style: "compact" })
                    : t("local-llm.market.unknown"))}
              </Text>
              {r.installed ? (
                <Badge tier="chip" variant="green">
                  {t("local-llm.market-detail.quantized.installed")}
                </Badge>
              ) : r.machine_fit && fitText ? (
                <Badge tier="chip" variant={fitBadgeVariant(r.machine_fit.label)}>
                  {fitText}
                </Badge>
              ) : (
                <Badge tier="chip" variant="neutral">
                  {t("local-llm.market.fit.unestimable")}
                </Badge>
              )}
              <Tooltip content={noInstText}>
                <StackItem>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={disabled}
                    title={noInstText}
                    onClick={() => onInstallQuant(r)}
                  >
                    {t("local-llm.market.task.install")}
                  </Button>
                </StackItem>
              </Tooltip>
            </HStack>
          );
        })}
      </Stack>
    </Card>
  );
}

export function MarketDetailReadmeCard({ tags, readme }: { tags: string[]; readme: string | null }) {
  const { t } = usePluginMessages();
  return (
    <Card
      variant="solid"
      padded={false}
      overflow="hidden"
      contentXstyle={s.flushContent}
      data-testid="market-detail-readme-card"
    >
      <CardHead density="flush" icon={SdDoc} title={t("local-llm.market-detail.readme.title")} />
      <VStack gap={3} xstyle={s.readmeBody}>
        {tags.length > 0 && (
          <HStack gap={1.5} wrap="wrap" data-testid="market-detail-tags">
            {tags.map((tag) => (
              <Badge key={tag} tier="chip" variant="neutral">
                {tag}
              </Badge>
            ))}
          </HStack>
        )}
        {readme ? (
          <Stack isScrollable xstyle={s.readmeScroll}>
            <Readme text={readme} />
          </Stack>
        ) : (
          <Text type="supporting" color="secondary">
            {t("local-llm.market-detail.readme.empty")}
          </Text>
        )}
      </VStack>
    </Card>
  );
}
