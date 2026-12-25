import { useEffect, useRef, useState } from "react";
import { StickyHostActionKey, freshKey } from "@soiadeck/client-sdk-ts/host-action";
import { startModel, stopModel, testModel, uninstallModel } from "../../api/model-actions";
import { usePluginMessages } from "../../i18n";
import { refreshModels } from "../../state/store";
import type { Model } from "../../types/dto";
import { fetchModelsSnapshot, rescanModels } from "./api";
import { failureText, localizeSentences } from "../../lib/sentence";
import { rejectedConflict, sharedNames, type ServiceConfirm } from "../../lib/shared-service";

export type ModelsActionMsg = { text: string; bad?: boolean; error?: unknown; logModel?: string } | null;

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
  const [busy, setBusy] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<ServiceConfirm | null>(null);
  const [uninstallTarget, setUninstallTarget] = useState<Model | null>(null);
  const [uninstalling, setUninstalling] = useState(false);
  const [msg, setMsg] = useState<ModelsActionMsg>(null);
  const [rescanning, setRescanning] = useState(false);
  const [refreshedAt, setRefreshedAt] = useState<number | null>(null);
  const aliveRef = useRef(true);
  const startKeys = useRef(new StickyHostActionKey());

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
    };
  }, []);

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
      await refreshModels();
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
    setBusy(name);
    setMsg({ text: t("local-llm.models.test.running", { name }) });
    try {
      const r = localizeSentences(await testModel(config, freshKey()), t);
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
            },
      );
      refreshModels();
    } catch (e) {
      setMsg({ text: failureText(e, t), bad: true });
    } finally {
      setBusy(null);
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
    setBusy(name);
    setConfirming(null);
    setMsg({
      text:
        kind === "start" ? t("local-llm.models.act.starting", { name }) : t("local-llm.models.act.stopping", { name }),
    });
    try {
      const r =
        kind === "start"
          ? await startModel(
              config,
              agreed,
              startKeys.current.headers(`${config}:${agreed.join()}:${options?.reassignPort ? "rp" : ""}`),
              options,
            )
          : await stopModel(config, model?.runtime_generation, agreed, freshKey());
      if (kind === "start") startKeys.current.release();
      if (kind === "start") {
        if (r.reassigned_from_port != null && r.port != null) {
          setMsg({
            text: t("local-llm.models.act.started-reassigned", {
              name,
              old_port: r.reassigned_from_port,
              port: r.port,
            }),
          });
        } else {
          setMsg({ text: r.output?.trim().split("\n").pop() || t("local-llm.models.act.started", { name }) });
        }
      } else {
        setMsg({ text: r.output?.trim().split("\n").pop() || t("local-llm.models.act.stopped", { name }) });
      }
    } catch (e) {
      if (kind === "start") startKeys.current.fail(e);
      const conflict = rejectedConflict(e);
      if (conflict) {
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
        setMsg({ text: failureText(e, t), bad: true, error: e, logModel: kind === "start" ? name : undefined });
      }
    } finally {
      refreshModels(true);
      setBusy(null);
    }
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
      await refreshModels(true);
    } catch (e) {
      setUninstallTarget(null);
      setMsg({ text: failureText(e, t), bad: true, error: e });
    } finally {
      setUninstalling(false);
    }
  }

  return {
    busy,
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
    doUninstall,
  };
}
