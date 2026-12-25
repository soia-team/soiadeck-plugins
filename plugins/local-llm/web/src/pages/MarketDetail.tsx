import { useCallback, useEffect, useState } from "react";
import { ApiError } from "@soiadeck/client-sdk-ts";
import { freshKey } from "@soiadeck/client-sdk-ts/host-action";
import { ErrorCodeNotice, useErrorCode } from "@soiadeck/error-view-ts";
import { useLocale } from "@soiadeck/i18n-ts";
import {
  Banner,
  Button,
  DetailFrame,
  EmptyState,
  ErrorCode,
  Grid,
  HStack,
  SdDownload,
  SdExternal,
  SdMarket,
  StackItem,
  Text,
  Tooltip,
  VStack,
} from "@soiadeck/ui-system-ts";
import { InstallDialog } from "../components/InstallDialog";
import { usePluginMessages, type PluginT } from "../i18n";
import { go } from "../state/host-router";
import type { MarketMachine, MarketModel, MarketSourceId } from "../types/dto";
import { marketDetailStyles as s } from "./market-detail.stylex";
import {
  MarketDetailFilesCard,
  MarketDetailFitCard,
  MarketDetailLocalCard,
  MarketDetailQuantizedCard,
  MarketDetailReadmeCard,
  MarketDetailSkeleton,
} from "./Market/MarketDetailCards";
import { fetchMarketMachine, fetchMarketModelDetailSlow, installMarketModel } from "./Market/api";
import { detailToInstallModel, quantizedToInstallModel } from "./Market/market-detail-adapter";
import { getLastMarketCtx } from "./Market/market-view";
import {
  FIT_TONE,
  type MarketModelDetailWithAccess,
  type NoInstallReason,
  fmtShortDate,
  noInstallReason,
  noInstallText,
  openUpstream,
} from "./Market/model";
import { failureText, localizeSentences } from "../lib/sentence";

function DetailErrorNotice({ error, onRetry, title }: { error: unknown; onRetry: () => void; title: string }) {
  const errorProps = useErrorCode(error, onRetry);
  return <ErrorCode {...errorProps} title={title} />;
}

function buildDetailMeta(
  det: MarketModelDetailWithAccess,
  blockReason: NoInstallReason,
  locale: string,
  t: PluginT,
): string {
  const shortDate = fmtShortDate(det.last_modified, locale);
  return [
    shortDate ? t("local-llm.market-detail.meta.updated", { date: shortDate }) : null,
    blockReason === "gated"
      ? t("local-llm.market-detail.meta.gated")
      : blockReason === "private"
        ? t("local-llm.market-detail.meta.private")
        : null,
    t("local-llm.market-detail.meta.license", { license: det.license || t("local-llm.market.unknown") }),
    det.local ? t("local-llm.market-detail.local.title") : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

function DetailHeaderActions({
  det,
  srcName,
  blockReason,
  blockText,
  onInstall,
  t,
}: {
  det: MarketModelDetailWithAccess;
  srcName: string;
  blockReason: NoInstallReason;
  blockText: string | undefined;
  onInstall: () => void;
  t: PluginT;
}) {
  const isOver = Boolean(det.machine_fit && FIT_TONE[det.machine_fit.label] === "over");
  const installTip = blockText ?? (isOver ? t("local-llm.market-detail.install.over-hint") : undefined);
  return (
    <HStack gap={2} wrap="wrap">
      {det.page_url && (
        <Button
          size="sm"
          variant="ghost"
          leading={<SdExternal size={14} />}
          onClick={() => openUpstream(det.page_url!)}
          title={det.page_url}
        >
          {t("local-llm.market-detail.open-upstream", { source: srcName })}
        </Button>
      )}
      {!det.local && (
        <Tooltip content={installTip}>
          <StackItem>
            <Button
              size="sm"
              variant="primary"
              leading={<SdDownload size={14} />}
              disabled={Boolean(blockReason) || isOver}
              title={installTip}
              onClick={onInstall}
              data-testid="market-detail-install-btn"
            >
              {t("local-llm.market.task.install")}
            </Button>
          </StackItem>
        </Tooltip>
      )}
    </HStack>
  );
}

function useMarketDetailData(id: string, source: MarketSourceId) {
  const [det, setDet] = useState<MarketModelDetailWithAccess | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [reloadTick, setReloadTick] = useState(0);
  const [mach, setMach] = useState<MarketMachine | null>(null);
  const [machErr, setMachErr] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    queueMicrotask(() => {
      if (!alive) return;
      setLoading(true);
      setErr(null);
      setDet(null);
    });
    fetchMarketModelDetailSlow(id, source)
      .then((d) => {
        if (!alive) return;
        if (d.error) setErr(d.error);
        else setDet(d);
      })
      .catch((e) => {
        if (alive) setErr(e);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [id, source, reloadTick]);

  useEffect(() => {
    let alive = true;
    fetchMarketMachine()
      .then((m) => {
        if (alive) setMach(m);
      })
      .catch((e) => {
        if (alive) setMachErr((e as Error).message);
      });
    return () => {
      alive = false;
    };
  }, []);

  const reload = useCallback(() => setReloadTick((n) => n + 1), []);
  return { det, err, loading, mach, machErr, reload };
}

/**
 * Market model detail page: route parameter uses `source:repo_id` with `/` escaped by `go()`.
 */
export function MarketDetail({ arg, onBack }: { arg: string; onBack: () => void }) {
  const { t, locale } = usePluginMessages();
  const { t: platformT } = useLocale();
  const sep = arg.indexOf(":");
  const source: MarketSourceId = sep > 0 && arg.slice(0, sep) === "ms" ? "ms" : "hf";
  const id = sep > 0 ? arg.slice(sep + 1) : arg;

  const reply = useMarketDetailData(id, source);
  const { err, loading, machErr, reload } = reply;
  const { det, mach } = localizeSentences({ det: reply.det, mach: reply.mach }, t);
  const [ctx, setCtx] = useState<number>(() => getLastMarketCtx());
  const [askInstall, setAskInstall] = useState<MarketModel | null>(null);
  const [installing, setInstalling] = useState(false);
  const [installMsg, setInstallMsg] = useState<string | null>(null);
  const [installError, setInstallError] = useState<unknown>(null);

  async function doInstall(dir: string) {
    if (!askInstall) return;
    setInstalling(true);
    setInstallError(null);
    setInstallMsg(null);
    try {
      const targetSource: MarketSourceId = askInstall.sources.includes("hf") ? "hf" : "ms";
      const r = await installMarketModel(askInstall.id, targetSource, dir, freshKey());
      setAskInstall(null);
      setInstallMsg(
        r.replayed
          ? t("local-llm.market.install.accepted", { name: askInstall.name, state: r.state })
          : t("local-llm.market.install.started", { name: askInstall.name }),
      );
    } catch (e) {
      if (e instanceof ApiError) setInstallError(e);
      else setInstallError(failureText(e, t));
    } finally {
      setInstalling(false);
    }
  }

  const srcName = t(source === "ms" ? "local-llm.source.ms" : "local-llm.source.hf");
  const blockReason = det ? noInstallReason(det) : null;
  const blockText = noInstallText(blockReason, t);
  const metaText = det ? buildDetailMeta(det, blockReason, locale, t) : null;

  return (
    <DetailFrame
      moduleLabel={t("local-llm.market.title")}
      listLabel={t("local-llm.tabs.market")}
      currentLabel={id}
      breadcrumbLabel={platformT("platform.detail.breadcrumb")}
      backLabel={platformT("platform.detail.back")}
      onBack={onBack}
      headerLayout="stacked"
      responsive
      data-testid="detail-frame-llm-market-detail"
      title={
        <Text as="span" family="mono" weight="bold">
          {id}
        </Text>
      }
      subtitle={
        metaText ? (
          <Text as="span" color="secondary">
            {metaText}
          </Text>
        ) : undefined
      }
      actions={
        det ? (
          <DetailHeaderActions
            det={det}
            srcName={srcName}
            blockReason={blockReason}
            blockText={blockText}
            onInstall={() => setAskInstall(detailToInstallModel(det, source, locale))}
            t={t}
          />
        ) : undefined
      }
    >
      <VStack gap={4} xstyle={s.page} data-testid="llm-market-detail-page">
        {installMsg && (
          <Banner tier="note" status="success" title={installMsg} isDismissable onDismiss={() => setInstallMsg(null)} />
        )}
        {installError ? <ErrorCodeNotice error={installError} /> : null}

        {err ? (
          <DetailErrorNotice error={err} onRetry={reload} title={t("local-llm.market-detail.error.title", { id })} />
        ) : loading ? (
          <MarketDetailSkeleton />
        ) : !det ? (
          <EmptyState
            icon={<SdMarket size={24} />}
            iconTile="page"
            appearance="page"
            title={t("local-llm.market-detail.empty.text")}
            description={t("local-llm.market-detail.empty.desc")}
            actions={
              <Button size="sm" variant="secondary" onClick={onBack}>
                {platformT("platform.detail.back")}
              </Button>
            }
          />
        ) : (
          <>
            {blockText && (
              <Banner
                tier="note"
                status="warning"
                title={blockText}
                description={t("local-llm.market-detail.no-install.desc")}
                data-testid="market-detail-no-install-banner"
              />
            )}

            <Grid xstyle={s.r21}>
              <MarketDetailFitCard det={det} ctx={ctx} onPick={setCtx} />
              <MarketDetailFilesCard files={det.files ?? []} />
            </Grid>

            {det.local && <MarketDetailLocalCard local={det.local} />}

            {!!det.quantized?.length && (
              <MarketDetailQuantizedCard
                rows={det.quantized}
                noInstText={blockText}
                onOpenQuant={(quantId) => go("llm", "market-detail", `hf:${quantId}`)}
                onInstallQuant={(row) => setAskInstall(quantizedToInstallModel(det, row, "hf"))}
              />
            )}

            <MarketDetailReadmeCard tags={det.tags ?? []} readme={det.readme} />
          </>
        )}

        {askInstall && (
          <InstallDialog
            model={askInstall}
            machine={mach}
            machineLoading={!mach && !machErr}
            machineError={machErr}
            busy={installing}
            onCancel={() => setAskInstall(null)}
            onConfirm={doInstall}
          />
        )}
      </VStack>
    </DetailFrame>
  );
}
