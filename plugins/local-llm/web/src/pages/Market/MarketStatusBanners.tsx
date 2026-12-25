import type { RefObject } from "react";
import { ErrorCodeNotice } from "@soiadeck/error-view-ts";
import { Banner, Button, ErrorCode, StackItem } from "@soiadeck/ui-system-ts";
import type { PluginT } from "../../i18n";
import { marketStyles as s } from "./market.stylex";

export function MarketStatusBanners({
  upstreamMsg,
  installMsg,
  onDismissInstallMsg,
  installError,
  listTop,
  srcExtraNotes,
  showLoading,
  filteredOut,
  activeFilters,
  clearFilters,
  t,
}: {
  upstreamMsg: string | null;
  installMsg: { text: string; bad?: boolean } | null;
  onDismissInstallMsg: () => void;
  installError: unknown;
  listTop: RefObject<HTMLDivElement | null>;
  srcExtraNotes: string[];
  showLoading: boolean;
  filteredOut: number;
  activeFilters: Array<[string, string, () => void]>;
  clearFilters: () => void;
  t: PluginT;
}) {
  return (
    <>
      {upstreamMsg && (
        <ErrorCode
          tone="warning"
          title={t("local-llm.market.upstream.partial-title")}
          remedy={upstreamMsg}
          displayCode="LLM-1022"
          programCode="provider.market.source_timeout"
        />
      )}

      {installMsg &&
        (installMsg.bad ? (
          <ErrorCodeNotice error={installMsg.text} />
        ) : (
          <Banner tier="note" status="success" title={installMsg.text} isDismissable onDismiss={onDismissInstallMsg} />
        ))}
      {installError ? <ErrorCodeNotice error={installError} /> : null}

      <StackItem ref={listTop} aria-hidden="true" xstyle={s.anchor} />

      {srcExtraNotes.length > 0 && !showLoading && (
        <Banner tier="note" status="info" title={srcExtraNotes.join(t("local-llm.market.src-note.separator"))} />
      )}

      {filteredOut > 0 && !showLoading && (
        <Banner
          tier="note"
          status="info"
          title={
            activeFilters.length > 0
              ? t("local-llm.market.filtered.with", {
                  count: filteredOut,
                  filters: activeFilters
                    .map(([dim, label]) => t("local-llm.market.active.token", { dim, label }))
                    .join(t("local-llm.market.filtered.separator")),
                })
              : t("local-llm.market.filtered.title", { count: filteredOut })
          }
          endContent={
            <Button size="sm" variant="ghost" onClick={clearFilters} data-testid="market-banner-clear">
              {t("local-llm.market.filter.clear")}
            </Button>
          }
        />
      )}
    </>
  );
}
