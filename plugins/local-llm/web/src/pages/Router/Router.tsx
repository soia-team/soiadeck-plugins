import { ErrorCodeNotice } from "@soiadeck/error-view-ts";
import {
  ActionConfirmDialog,
  Banner,
  ListLayout,
  PageHeader,
  StackItem,
  Tabs,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import { llmTabsRow } from "../../components/llm-navigation";
import { useLlmPageTabs } from "../../hooks/use-llm-navigation";
import { ROUTER_STATE_UNAVAILABLE_ERROR, useRouterController } from "../../hooks/use-router-controller";
import { usePluginMessages } from "../../i18n";
import { RouterConnectionCards } from "./RouterConnectionCards";
import { RouterHeroCard } from "./RouterHeroCard";
import { RouterModelsCard } from "./RouterModelsCard";
import { RouterSkeleton } from "./RouterSkeleton";
import { routerStyles as s } from "./router.stylex";

export function Router() {
  const { t } = usePluginMessages();
  const pageTabs = useLlmPageTabs("router", t);
  const ctrl = useRouterController(t);
  const r = ctrl.router;

  const copyLabels = {
    copy: t("local-llm.gateway.copy"),
    copied: t("local-llm.gateway.copied"),
  };
  const onCopyFailed = (value: string) => {
    window.prompt(t("local-llm.gateway.copy.failed"), value);
  };

  const facts = [
    t("local-llm.router.page.fact-aggregate"),
    t("local-llm.router.page.fact-compat", { port: r ? `:${r.port}` : "—" }),
    t("local-llm.router.page.fact-autostart"),
  ];

  return (
    <ListLayout data-testid="list-layout-llm-router">
      <VStack gap={0} xstyle={s.page} data-testid="llm-router-page">
        <PageHeader title={t("local-llm.gateway.section")} facts={facts} data-testid="router-page-header" />

        {pageTabs && (
          <StackItem xstyle={llmTabsRow} data-testid="llm-tabs">
            <Tabs {...pageTabs} />
          </StackItem>
        )}

        {ctrl.loading && !r ? (
          <RouterSkeleton />
        ) : !r ? (
          <ErrorCodeNotice error={ctrl.slotError ?? ROUTER_STATE_UNAVAILABLE_ERROR} onRetry={ctrl.refresh} />
        ) : (
          <VStack gap={0} xstyle={s.stack} data-testid="llm-router-content">
            <RouterHeroCard
              router={r}
              visualState={ctrl.visualState}
              busy={ctrl.busy}
              copyLabels={copyLabels}
              onCopyFailed={onCopyFailed}
              onStart={() => void ctrl.runAction("start")}
              onAskRestart={() => ctrl.setConfirm("restart")}
              onAskStop={() => ctrl.setConfirm("stop")}
            />

            {ctrl.slotError && <ErrorCodeNotice error={ctrl.slotError} onRetry={ctrl.refresh} />}

            {ctrl.actionError ? (
              <ErrorCodeNotice error={ctrl.actionError} />
            ) : (
              ctrl.actionNotice && (
                <Banner
                  tier="note"
                  status={ctrl.actionNotice.status}
                  title={ctrl.actionNotice.text}
                  isDismissable={ctrl.actionNotice.status === "success"}
                  onDismiss={ctrl.clearActionNotice}
                  data-testid="router-action-banner"
                />
              )
            )}

            {r.running && r.healthy === false && (
              <Banner
                tier="note"
                status="warning"
                title={t("local-llm.router.state.unhealthy")}
                description={t("local-llm.router.warn.unhealthy.body", { port: r.port })}
                data-testid="router-warn-unhealthy"
              />
            )}

            {r.running && r.compatible === false && (
              <Banner
                tier="note"
                status="warning"
                title={t("local-llm.router.warn.incompatible.label")}
                description={t("local-llm.gateway.warn.incompatible.body")}
                data-testid="router-warn-incompatible"
              />
            )}

            {r.running && r.stale && (
              <Banner
                tier="note"
                status="warning"
                title={t("local-llm.router.warn.stale.label")}
                description={t("local-llm.router.warn.stale.body", { port: `:${r.port}` })}
                data-testid="router-warn-stale"
              />
            )}

            {r.running && r.from_repo === false && (
              <Banner
                tier="note"
                status="warning"
                title={t("local-llm.gateway.warn.foreign.title", { port: r.port })}
                description={
                  <>
                    {r.script_running ? (
                      <>{t("local-llm.gateway.warn.foreign.running-in", { path: r.script_running })} </>
                    ) : null}
                    {t("local-llm.gateway.warn.foreign.body")}
                  </>
                }
                data-testid="router-warn-foreign"
              />
            )}

            <RouterModelsCard
              router={r}
              visualState={ctrl.visualState}
              bindings={ctrl.bindings}
              binding={ctrl.binding}
              bindError={ctrl.bindError}
              onRebind={() => void ctrl.rebind()}
            />

            <RouterConnectionCards endpoint={r.endpoint} copyLabels={copyLabels} onCopyFailed={onCopyFailed} />
          </VStack>
        )}

        <ActionConfirmDialog
          isOpen={ctrl.confirm !== null}
          onOpenChange={(open) => {
            if (!open) ctrl.setConfirm(null);
          }}
          tone={ctrl.confirm === "stop" ? "danger" : "default"}
          title={
            ctrl.confirm === "stop"
              ? t("local-llm.gateway.act.confirm-stop")
              : t("local-llm.gateway.act.confirm-restart")
          }
          cancelLabel={t("local-llm.gateway.act.cancel")}
          confirmLabel={
            ctrl.confirm === "stop"
              ? t("local-llm.gateway.act.confirm-stop-action")
              : t("local-llm.gateway.act.confirm-restart-action")
          }
          pending={ctrl.busy !== null}
          onConfirm={() => {
            if (ctrl.confirm) return ctrl.runAction(ctrl.confirm);
          }}
          data-testid="router-confirm-dialog"
        >
          <Text as="p" type="body" color="secondary">
            {ctrl.confirm === "stop"
              ? t("local-llm.router.confirm.stop.body")
              : t("local-llm.router.confirm.restart.body")}
          </Text>
        </ActionConfirmDialog>
      </VStack>
    </ListLayout>
  );
}
