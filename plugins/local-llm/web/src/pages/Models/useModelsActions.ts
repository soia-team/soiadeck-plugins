import { useEffect, useRef, useState } from "react";
import { StickyHostActionKey, freshKey } from "@soiadeck/client-sdk-ts/host-action";
import { ApiError } from "@soiadeck/client-sdk-ts";
import {
  submitStartModel,
  submitStopModel,
  testModel,
  uninstallModel,
  type ModelActionResult,
} from "../../api/model-actions";
import { usePluginMessages } from "../../i18n";
import {
  beginOptimisticModelOp,
  clearModelOperation,
  hydrateActiveModelOperations,
  markModelOpAccepted,
  markModelOpFailed,
  subscribeModelOperationSettled,
  syncActiveOpsFromModels,
  useActiveOpClock,
  useModelOperations,
  waitForModelOperation,
} from "../../state/model-operations";
import { refreshModelsAfterAction } from "../../state/store";
import type { Model } from "../../types/dto";
import { fetchModelsSnapshot, rescanModels } from "./api";
import { failureText, localizeSentences } from "../../lib/sentence";
import { isActiveOpPhase, isAnyModelBusy } from "../../lib/model-lifecycle";
import { rejectedConflict, sharedNames, type ServiceConfirm } from "../../lib/shared-service";

export type ModelsRetryTarget = { kind: "start" | "stop" | "test"; config: string; name: string };

export type ModelsActionMsg = {
  text: string;
  bad?: boolean;
  error?: unknown;
  logModel?: string;
  retryAction?: ModelsRetryTarget;
} | null;

/** Trigger directory rescan and poll `/api/models` snapshot until async scan settles. */
async function pollModelsRescan(
  isAlive: () => boolean,
): Promise<{ models: number; running: number; error: string | null } | null> {
  let d = await rescanModels();
  for (let step = 0; step < 25 && isAlive() && (d.refreshing || d.rescan?.state === "running"); step += 1) {
    await new Promise((resolve) => setTimeout(resolve, 300));
    if (!isAlive()) return null;
    d = await fetchModelsSnapshot();
  }
  if (!isAlive()) return null;
  const ms = d.models || [];
  return { models: ms.length, running: ms.filter((m) => m.running).length, error: d.rescan?.error ?? null };
}

/** Encapsulate rescan, test, start/stop, and uninstall actions for the Models page. */
export function useModelsActions(all: readonly Model[]) {
  const { t } = usePluginMessages();
  const operations = useModelOperations();
  const [confirming, setConfirming] = useState<ServiceConfirm | null>(null);
  const [uninstallTarget, setUninstallTarget] = useState<Model | null>(null);
  const [uninstalling, setUninstalling] = useState(false);
  const [msg, setMsg] = useState<ModelsActionMsg>(null);
  const [rescanning, setRescanning] = useState(false);
  const [refreshedAt, setRefreshedAt] = useState<number | null>(null);
  const aliveRef = useRef(true);
  const startKeys = useRef(new Map<string, StickyHostActionKey>());
  const tRef = useRef(t);
  tRef.current = t;
  const allRef = useRef(all);
  allRef.current = all;

  const hasActiveOp =
    all.some((m) => isAnyModelBusy(m.config ? operations[m.config] : null, m.state, m.active_operation)) ||
    Object.values(operations).some((op) => isActiveOpPhase(op.phase));
  const nowMs = useActiveOpClock(hasActiveOp);

  const errorFormat = (error: unknown) => ({
    message: failureText(error, tRef.current),
    code: error instanceof ApiError ? (error.code ?? null) : null,
  });

  useEffect(() => {
    aliveRef.current = true;
    void hydrateActiveModelOperations(
      (config) => allRef.current.find((m) => m.config === config)?.name ?? config,
      errorFormat,
    );
    const unsub = subscribeModelOperationSettled((_config, entry) => {
      if (!aliveRef.current) return;
      if (entry.phase === "succeeded") {
        if (entry.kind === "start") {
          setMsg({
            text:
              entry.reassignedFromPort != null && entry.port != null
                ? tRef.current("local-llm.models.act.started-reassigned", {
                    name: entry.name,
                    old_port: entry.reassignedFromPort,
                    port: entry.port,
                  })
                : entry.summaryText || tRef.current("local-llm.models.act.started", { name: entry.name }),
          });
        } else if (entry.kind === "stop") {
          setMsg({
            text: entry.summaryText || tRef.current("local-llm.models.act.stopped", { name: entry.name }),
          });
        }
      } else if (entry.phase === "failed" && entry.errorMessage) {
        setMsg({
          text: entry.errorMessage,
          bad: true,
          logModel: entry.logModel ?? undefined,
          retryAction: { kind: entry.kind, config: entry.config, name: entry.name },
        });
      }
    });
    return () => {
      aliveRef.current = false;
      unsub();
    };
  }, []);

  useEffect(() => {
    if (all.length === 0) return;
    syncActiveOpsFromModels(all, errorFormat);
  }, [all]);

  function startKeyFor(config: string): StickyHostActionKey {
    let key = startKeys.current.get(config);
    if (!key) {
      key = new StickyHostActionKey();
      startKeys.current.set(config, key);
    }
    return key;
  }

  async function rescan() {
    setRescanning(true);
    setMsg({ text: t("local-llm.models.rescan.scanning") });
    try {
      const outcome = await pollModelsRescan(() => aliveRef.current);
      if (!outcome) return;
      setMsg(
        outcome.error
          ? { text: t("local-llm.models.rescan.failed", { error: outcome.error }), bad: true }
          : { text: t("local-llm.models.rescan.done", { models: outcome.models, running: outcome.running }) },
      );
      await refreshModelsAfterAction();
    } catch (e) {
      if (aliveRef.current)
        setMsg({ text: t("local-llm.models.rescan.failed", { error: (e as Error).message }), bad: true });
    } finally {
      if (aliveRef.current) {
        setRescanning(false);
        setRefreshedAt(Date.now());
      }
    }
  }

  async function test(config: string, name: string) {
    if (isAnyModelBusy(operations[config], "", null)) return;
    beginOptimisticModelOp(config, name, "test");
    setMsg({ text: t("local-llm.models.test.running", { name }) });
    try {
      const r = localizeSentences(await testModel(config, freshKey()), t);
      clearModelOperation(config);
      if (!aliveRef.current) return;
      setMsg(
        r.ok
          ? {
              text: [
                t("local-llm.models.test.passed", { name }),
                `${r.latency_ms ?? "?"} ms`,
                r.tok_s ? `${r.tok_s.toFixed(1)} tok/s` : null,
                r.reply_excerpt ? t("local-llm.models.test.reply", { text: r.reply_excerpt.slice(0, 20) }) : null,
              ]
                .filter(Boolean)
                .join(" · "),
            }
          : {
              text: t("local-llm.models.test.failed", {
                name,
                error: r.error ?? t("local-llm.models.test.unknown-reason"),
              }),
              bad: true,
              retryAction: { kind: "test", config, name },
            },
      );
      void refreshModelsAfterAction();
    } catch (e) {
      clearModelOperation(config);
      if (aliveRef.current) {
        setMsg({ text: failureText(e, t), bad: true, retryAction: { kind: "test", config, name } });
      }
    }
  }

  function askStop(model: Model) {
    setConfirming({ name: model.name, kind: "stop", others: sharedNames(model.service) });
  }

  async function act(
    kind: "start" | "stop",
    config: string,
    name: string,
    acknowledged?: string[],
    options?: { reassignPort?: boolean },
  ) {
    const model = all.find((m) => m.config === config);
    if (isAnyModelBusy(operations[config], model?.state ?? "", model?.active_operation)) {
      return;
    }
    const atRisk = sharedNames(model?.service);
    if (!acknowledged && !options?.reassignPort && kind === "start" && atRisk.length > 0) {
      const isSharedProc = model?.service?.shared_process === true;
      setConfirming({
        name,
        kind,
        others: atRisk,
        port: model?.service?.port ?? model?.port ?? null,
        conflictKind: isSharedProc ? "shared_service" : "port_conflict",
        canReassignPort: !isSharedProc && model?.engine !== "omlx",
      });
      return;
    }
    const agreed = acknowledged ?? [];
    const stickyKey = kind === "start" ? startKeyFor(config) : null;
    beginOptimisticModelOp(config, name, kind);
    setConfirming(null);
    setMsg({
      text:
        kind === "start" ? t("local-llm.models.act.starting", { name }) : t("local-llm.models.act.stopping", { name }),
    });
    try {
      const accepted =
        kind === "start"
          ? await submitStartModel(
              config,
              agreed,
              stickyKey!.headers(`${config}:${agreed.join()}:${options?.reassignPort ? "rp" : ""}`),
              options,
            )
          : await submitStopModel(config, model?.runtime_generation, agreed, freshKey());
      markModelOpAccepted(config, accepted.operation_id, accepted.state);
      if (aliveRef.current && kind === "start" && accepted.state === "queued") {
        setMsg({ text: t("local-llm.models.act.queued", { name }) });
      }
      const outcome = await waitForModelOperation<ModelActionResult>(config, accepted.operation_id, {
        onErrorFormat: errorFormat,
      });
      if (outcome.status === "succeeded") {
        stickyKey?.release();
        const result = outcome.operation.result;
        if (aliveRef.current) {
          if (kind === "start") {
            setMsg({
              text:
                result?.reassigned_from_port != null && result?.port != null
                  ? t("local-llm.models.act.started-reassigned", {
                      name,
                      old_port: result.reassigned_from_port,
                      port: result.port,
                    })
                  : result?.output?.trim().split("\n").pop() || t("local-llm.models.act.started", { name }),
            });
          } else {
            setMsg({
              text: result?.output?.trim().split("\n").pop() || t("local-llm.models.act.stopped", { name }),
            });
          }
        }
      } else if (outcome.status === "failed") {
        stickyKey?.fail(outcome.error);
      }
    } catch (e) {
      stickyKey?.fail(e);
      const conflict = rejectedConflict(e);
      if (conflict) {
        clearModelOperation(config);
        setConfirming({
          name,
          kind,
          others: conflict.others,
          port: conflict.port,
          conflictKind: conflict.conflictKind,
          canReassignPort: conflict.canReassignPort,
        });
        setMsg(null);
      } else {
        const message = failureText(e, t);
        markModelOpFailed(config, message, e instanceof ApiError ? (e.code ?? null) : null);
        if (aliveRef.current) {
          setMsg({
            text: message,
            bad: true,
            error: e,
            logModel: kind === "start" ? name : undefined,
            retryAction: { kind, config, name },
          });
        }
      }
    }
  }

  function retryAction(target: ModelsRetryTarget) {
    if (target.kind === "test") {
      void test(target.config, target.name);
      return;
    }
    void act(target.kind, target.config, target.name);
  }

  async function doUninstall() {
    const target = uninstallTarget;
    if (!target) return;
    setUninstalling(true);
    try {
      const r = await uninstallModel(target.name, freshKey());
      setUninstallTarget(null);
      setMsg({
        text: t("local-llm.models.uninstall.done", {
          name: target.name,
          size: r.freed ?? (target.size || t("local-llm.models.uninstall.space")),
        }),
      });
      await refreshModelsAfterAction();
    } catch (e) {
      setUninstallTarget(null);
      setMsg({ text: failureText(e, t), bad: true, error: e });
    } finally {
      setUninstalling(false);
    }
  }

  return {
    operations,
    nowMs,
    confirming,
    setConfirming,
    askStop,
    uninstallTarget,
    setUninstallTarget,
    uninstalling,
    msg,
    setMsg,
    rescanning,
    refreshedAt,
    rescan,
    test,
    act,
    retryAction,
    doUninstall,
  };
}
