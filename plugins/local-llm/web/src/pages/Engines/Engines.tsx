import { useCallback, useEffect, useRef, useState } from "react";
import { StickyHostActionKey } from "@soiadeck/client-sdk-ts/host-action";
import { ErrorCodeNotice } from "@soiadeck/error-view-ts";
import {
  Banner,
  Button,
  Card,
  Grid,
  Icon,
  ListLayout,
  PageHeader,
  Skeleton,
  Spinner,
  StackItem,
  Tabs,
  Text,
  VStack,
} from "@soiadeck/ui-system-ts";
import type { RouterInfo } from "@soiadeck/client-sdk-ts/types";
import { useLocale } from "@soiadeck/i18n-ts";
import { useLlmPageTabs } from "../../hooks/use-llm-navigation";
import { EngineDialog } from "../../components/EngineDialog";
import { usePluginMessages } from "../../i18n";
import { localizeVenvNote } from "../../lib/engine-i18n";
import { refreshPlatformSlot, useLazyPlatformSlot } from "../../state/platform-slots";
import { cancelEnginesRefresh, refreshEngines, useEnginesSlot } from "../../state/store";
import type { BaseEnvResponse, EnginePlan, EnginesResponse } from "../../types/dto";
import { fetchBaseEnv, fetchEnginePlan, runEngineOp, runEngineVenv } from "./api";
import { BaseEnvSection } from "./BaseEnvSection";
import { EnginesGridSection } from "./EnginesGridSection";
import { enginesStyles as styles } from "./engines.stylex";
import { GatewaySection } from "./GatewaySection";
import { PortsBand } from "./PortsSection";
import { ServicesSection } from "./ServicesSection";

function EnginesSkeleton() {
  return (
    <VStack gap={4} data-testid="engines-skeleton">
      <Grid xstyle={styles.twoCol}>
        <Card>
          <Skeleton w={120} h={16} />
          <Skeleton w="100%" h={72} />
          <Skeleton w="100%" h={72} />
        </Card>
        <Card>
          <Skeleton w={120} h={16} />
          <Skeleton w="100%" h={54} />
          <Skeleton w="100%" h={88} />
        </Card>
      </Grid>
      <Card>
        <Skeleton w={140} h={16} />
        <Grid xstyle={styles.engineGrid}>
          {[0, 1, 2, 3, 4].map((i) => (
            <Card variant="solid" radius="box" key={i}>
              <Skeleton w="70%" h={16} />
              <Skeleton w="90%" h={12} />
              <Skeleton w="60%" h={22} />
            </Card>
          ))}
        </Grid>
      </Card>
      <Card>
        <Skeleton w={140} h={16} />
        <Skeleton w="100%" h={120} />
      </Card>
    </VStack>
  );
}

function buildHeaderFacts(
  d: EnginesResponse | null,
  base: BaseEnvResponse | null,
  baseError: unknown,
  router: RouterInfo | null,
  t: ReturnType<typeof usePluginMessages>["t"],
): string[] {
  if (!d) return [];
  const facts: string[] = [];
  const probeFailed = baseError != null && !base;
  let readyCount = 0;
  let unknownCount = 0;
  for (const e of d.engines) {
    if (e.installed) {
      readyCount += 1;
      continue;
    }
    const methodMissing = Boolean(base && e.manager && base.methods.find((m) => m.id === e.manager && !m.ready));
    if (probeFailed || methodMissing) unknownCount += 1;
  }
  facts.push(
    unknownCount > 0
      ? t("local-llm.engines.fact.installed-unknown", { ready: readyCount, unknown: unknownCount })
      : t("local-llm.engines.fact.installed", { ready: readyCount, total: d.engines.length }),
  );
  const showVenv = d.venv.visible !== false && d.pip_needed !== false;
  if (showVenv) {
    facts.push(
      probeFailed
        ? t("local-llm.engines.fact.venv-unknown")
        : d.venv.exists
          ? t("local-llm.engines.fact.venv-ready")
          : t("local-llm.engines.fact.venv-missing"),
    );
  }
  if (router) {
    facts.push(
      router.running
        ? t("local-llm.engines.fact.router-running", { port: router.port })
        : t("local-llm.engines.fact.router-stopped"),
    );
  }
  return facts;
}

function refreshButtonLabel(
  t: ReturnType<typeof usePluginMessages>["t"],
  refreshing: boolean,
  hasError: boolean,
): string {
  if (refreshing) return t("local-llm.engines.refreshing");
  return hasError ? t("local-llm.engines.retry") : t("local-llm.engines.refresh");
}

function useEngineOperations(t: ReturnType<typeof usePluginMessages>["t"]) {
  const [actionError, setActionError] = useState<unknown>(null);
  const [plan, setPlan] = useState<EnginePlan | null>(null);
  const [planningEngine, setPlanningEngine] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ text: string; bad?: boolean } | null>(null);
  const opKey = useRef(new StickyHostActionKey());

  async function ask(name: string, action: "install" | "uninstall") {
    setMsg(null);
    setActionError(null);
    setPlanningEngine(name);
    try {
      const pl = await fetchEnginePlan(name, action);
      if (pl.error) {
        setActionError(new Error(pl.error));
        return;
      }
      setPlan(pl);
    } catch (e) {
      setActionError(e);
    } finally {
      setPlanningEngine(null);
    }
  }

  async function run() {
    if (!plan) return;
    setBusy(true);
    setActionError(null);
    const t0 = Date.now();
    const signature = `${plan.action}:${plan.name}`;
    try {
      const r = await runEngineOp(plan.action, plan.name, opKey.current.headers(signature));
      opKey.current.settle(r);
      setPlan(null);
      const secs = Math.round((Date.now() - t0) / 1000);
      const actionLabel =
        plan.action === "install" ? t("local-llm.engines.action.install") : t("local-llm.engines.action.uninstall");
      if (r.replayed) {
        setMsg(
          r.operation_state === "in_progress"
            ? { text: t("local-llm.engines.msg.replaying", { action: actionLabel, name: plan.name }) }
            : {
                text: t("local-llm.engines.msg.replayed", {
                  action: actionLabel,
                  name: plan.name,
                  state:
                    r.operation_state === "completed"
                      ? t("local-llm.engines.state.completed")
                      : t("local-llm.engines.state.failed"),
                }),
                bad: r.operation_state !== "completed",
              },
        );
        await refreshEngines(true);
        return;
      }
      setMsg({
        text: t("local-llm.engines.msg.done", {
          action: actionLabel,
          name: plan.name,
          seconds: secs,
          version: r.version ? ` · ${r.version}` : "",
        }),
      });
      await refreshEngines(true);
    } catch (e) {
      opKey.current.fail(e);
      setPlan(null);
      setActionError(e);
      await refreshEngines(true);
    } finally {
      setBusy(false);
    }
  }

  return { actionError, plan, setPlan, planningEngine, busy, msg, setMsg, ask, run };
}

function useVenvOperations(t: ReturnType<typeof usePluginMessages>["t"], reloadBaseEnv: () => Promise<void>) {
  const [venvError, setVenvError] = useState<unknown>(null);
  const [venvConfirm, setVenvConfirm] = useState(false);
  const [venvPath, setVenvPath] = useState("");
  const [venvBusy, setVenvBusy] = useState(false);
  const [venvMsg, setVenvMsg] = useState<{ text: string; bad?: boolean } | null>(null);
  const venvKey = useRef(new StickyHostActionKey());

  async function createVenv() {
    const path = venvPath.trim();
    if (!path) return;
    setVenvBusy(true);
    setVenvError(null);
    setVenvMsg({ text: t("local-llm.engines.venv.creating") });
    try {
      const r = await runEngineVenv(path, venvKey.current.headers(`venv:${path}`));
      venvKey.current.settle(r);
      const noteCode = (r as { note_code?: string | null }).note_code;
      setVenvMsg({
        text: localizeVenvNote(r.note, Boolean(r.created), r.path ?? path, t, noteCode),
      });
      setVenvConfirm(false);
      await refreshEngines(true);
      void reloadBaseEnv();
    } catch (e) {
      venvKey.current.fail(e);
      setVenvMsg(null);
      setVenvError(e);
    } finally {
      setVenvBusy(false);
    }
  }

  return {
    venvError,
    venvConfirm,
    setVenvConfirm,
    venvPath,
    setVenvPath,
    venvBusy,
    venvMsg,
    setVenvMsg,
    createVenv,
  };
}

export function Engines({ pickDirectory = null }: { pickDirectory?: (() => Promise<string | null>) | null } = {}) {
  const { data: d, error: err } = useEnginesSlot();
  const routerSlot = useLazyPlatformSlot("router");
  const router = routerSlot.data as RouterInfo | null;
  const { t } = usePluginMessages();
  const { formatTime } = useLocale();
  const pageTabs = useLlmPageTabs("engines", t);

  const [base, setBase] = useState<BaseEnvResponse | null>(null);
  const [baseLoading, setBaseLoading] = useState(true);
  const [baseError, setBaseError] = useState<unknown>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [lastRefreshedAt, setLastRefreshedAt] = useState<number | null>(null);
  const aliveRef = useRef(true);

  const loadBaseEnv = useCallback(() => {
    setBaseLoading(true);
    setBaseError(null);
    return fetchBaseEnv()
      .then((r) => {
        if (!aliveRef.current) return;
        setBase(r);
        setBaseError(null);
      })
      .catch((e: unknown) => {
        if (!aliveRef.current) return;
        setBaseError(e);
      })
      .finally(() => {
        if (aliveRef.current) setBaseLoading(false);
      });
  }, []);

  const ops = useEngineOperations(t);
  const venvOps = useVenvOperations(t, loadBaseEnv);

  const retryAll = useCallback(async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      await Promise.all([
        refreshEngines(true),
        loadBaseEnv(),
        refreshPlatformSlot("router"),
        refreshPlatformSlot("settings"),
      ]);
    } finally {
      setRefreshing(false);
      setLastRefreshedAt(Date.now());
    }
  }, [loadBaseEnv, refreshing]);

  useEffect(() => {
    aliveRef.current = true;
    void refreshEngines();
    void fetchBaseEnv()
      .then((r) => {
        if (!aliveRef.current) return;
        setBase(r);
        setBaseError(null);
      })
      .catch((e: unknown) => {
        if (!aliveRef.current) return;
        setBaseError(e);
      })
      .finally(() => {
        if (aliveRef.current) setBaseLoading(false);
      });
    return () => {
      aliveRef.current = false;
      cancelEnginesRefresh();
    };
  }, []);

  const facts = buildHeaderFacts(d, base, baseError, router, t);
  if (lastRefreshedAt !== null) {
    facts.push(t("local-llm.engines.last-refreshed", { time: formatTime(lastRefreshedAt) }));
  }

  return (
    <ListLayout data-testid="list-layout-llm-engines">
      <VStack gap={4} xstyle={styles.page}>
        <PageHeader
          title={t("local-llm.engines.title")}
          facts={facts.length > 0 ? facts : undefined}
          actions={
            <Button
              size="sm"
              variant="secondary"
              leading={
                refreshing ? (
                  <Spinner size="sm" aria-hidden="true" />
                ) : (
                  <Icon name="refresh" size={14} aria-hidden="true" />
                )
              }
              onClick={() => void retryAll()}
              disabled={refreshing}
              aria-busy={refreshing}
              data-testid="engines-retry"
            >
              {refreshButtonLabel(t, refreshing, err != null)}
            </Button>
          }
          data-testid="engines-page"
        />

        {pageTabs && (
          <StackItem data-testid="llm-tabs">
            <Tabs {...pageTabs} />
          </StackItem>
        )}

        {ops.msg && (
          <Banner
            tier="note"
            status={ops.msg.bad ? "error" : "success"}
            title={ops.msg.text}
            isDismissable
            onDismiss={() => ops.setMsg(null)}
            data-testid="engines-act-msg"
          />
        )}
        {ops.actionError != null && <ErrorCodeNotice error={ops.actionError} />}
        {err != null && <ErrorCodeNotice error={err} onRetry={() => void retryAll()} />}

        {!d ? (
          err == null ? (
            <EnginesSkeleton />
          ) : null
        ) : (
          <VStack gap={4} minWidthZero>
            {baseError != null && !base && (
              <Banner
                tier="note"
                status="warning"
                title={t("local-llm.engines.base.probe-failed.title")}
                description={t("local-llm.engines.base.probe-failed.body")}
              />
            )}

            <BaseEnvSection
              venv={d.venv}
              showVenv={d.venv.visible !== false && d.pip_needed !== false}
              base={base}
              baseLoading={baseLoading}
              baseError={baseError}
              venvConfirm={venvOps.venvConfirm}
              venvPath={venvOps.venvPath}
              venvBusy={venvOps.venvBusy}
              venvMsg={venvOps.venvMsg}
              venvError={venvOps.venvError}
              pickDirectory={pickDirectory}
              onRescan={() => void loadBaseEnv()}
              onStartCreate={() => {
                venvOps.setVenvPath(base?.venv.path || d.venv.path);
                venvOps.setVenvMsg(null);
                venvOps.setVenvConfirm(true);
              }}
              onPathChange={venvOps.setVenvPath}
              onCreate={() => void venvOps.createVenv()}
              onCancelCreate={() => venvOps.setVenvConfirm(false)}
              onDismissVenvMsg={() => venvOps.setVenvMsg(null)}
            />

            <EnginesGridSection
              engines={d.engines}
              accels={d.accels}
              base={base}
              baseError={baseError}
              planningEngine={ops.planningEngine}
              onAsk={(name, action) => void ops.ask(name, action)}
              onRefresh={() => void retryAll()}
              onRescan={() => void retryAll()}
            />

            <GatewaySection />

            <PortsBand services={<ServicesSection />} />

            <Text as="p" type="supporting" color="secondary" xstyle={styles.footNote} data-testid="engines-footnote">
              {t("local-llm.engines.note")}
            </Text>

            {ops.plan && (
              <EngineDialog
                plan={ops.plan}
                busy={ops.busy}
                onCancel={() => ops.setPlan(null)}
                onConfirm={() => void ops.run()}
              />
            )}
          </VStack>
        )}
      </VStack>
    </ListLayout>
  );
}
