import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { ApiError } from "@soiadeck/client-sdk-ts";
import { freshKey, hostActionMessage } from "@soiadeck/client-sdk-ts/host-action";
import type { PluginT } from "../../i18n";
import { refreshModels } from "../../state/store";
import type { MarketLocal, MarketModel, MarketSourceId, MarketTask } from "../../types/dto";
import {
  cancelMarketTask,
  fetchMarketModelDetail,
  fetchMarketTasks,
  installMarketModel,
  uninstallMarketModel,
} from "./api";

export function useMarketTasks({
  alive,
  t,
  onAfterUninstall,
}: {
  alive: MutableRefObject<boolean>;
  t: PluginT;
  onAfterUninstall: () => Promise<void>;
}) {
  const [askInstall, setAskInstall] = useState<MarketModel | null>(null);
  const [installing, setInstalling] = useState(false);
  const [tasks, setTasks] = useState<MarketTask[]>([]);
  const [installMsg, setInstallMsg] = useState<{ text: string; bad?: boolean } | null>(null);
  const [installError, setInstallError] = useState<unknown>(null);
  const [askUninstall, setAskUninstall] = useState<MarketLocal | null>(null);
  const [uninstalling, setUninstalling] = useState(false);

  const anyActive = tasks.some((item) => item.state === "downloading" || item.state === "verifying");
  const doneSeen = useRef<Set<string>>(new Set());
  const firstPull = useRef(true);

  function applyTasks(list: MarketTask[]) {
    setTasks(list);
    // Seed initial completed tasks without invalidating the installed tab on first load.
    if (firstPull.current) {
      firstPull.current = false;
      for (const item of list) {
        if (item.state === "done") doneSeen.current.add(item.task_id);
      }
    } else {
      let newlyDone = false;
      for (const item of list) {
        if (item.state === "done" && !doneSeen.current.has(item.task_id)) {
          doneSeen.current.add(item.task_id);
          newlyDone = true;
        }
      }
      if (newlyDone) refreshModels();
    }
  }

  async function pullTasks() {
    try {
      const r = await fetchMarketTasks();
      if (!alive.current) return null;
      const list = r.tasks || [];
      applyTasks(list);
      return list;
    } catch {
      return null;
    }
  }

  useEffect(() => {
    if (!anyActive) return;
    const timer = setInterval(() => {
      void pullTasks();
    }, 1500);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [anyActive]);

  useEffect(() => {
    let active = true;
    void fetchMarketTasks()
      .then((r) => {
        if (!active || !alive.current) return;
        applyTasks(r.tasks || []);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function taskOf(id: string): MarketTask | undefined {
    return tasks.find((item) => item.id === id);
  }

  function showInstallFailure(error: unknown) {
    if (error instanceof ApiError && error.code?.startsWith("provider.market.")) {
      setInstallError(error);
      setInstallMsg(null);
      return;
    }
    setInstallError(null);
    setInstallMsg({ text: hostActionMessage(error, (error as Error).message) ?? "", bad: true });
  }

  async function doInstall(dir: string) {
    const m = askInstall;
    if (!m) return;
    setInstalling(true);
    setInstallError(null);
    try {
      const sources = Array.isArray(m.sources) ? m.sources : [];
      const source: MarketSourceId = sources.includes("hf") ? "hf" : (sources[0] ?? "hf");
      const r = await installMarketModel(m.id, source, dir, freshKey());
      if (!alive.current) return;
      setAskInstall(null);
      setInstallMsg(
        r.replayed
          ? { text: t("local-llm.market.install.accepted", { name: m.name, state: r.operation_state ?? "" }) }
          : { text: t("local-llm.market.install.started", { name: m.name }) },
      );
      await pullTasks();
    } catch (e) {
      if (alive.current) showInstallFailure(e);
    } finally {
      if (alive.current) setInstalling(false);
    }
  }

  async function askUninstallFor(m: MarketModel) {
    setInstallMsg(null);
    setInstallError(null);
    const sources = Array.isArray(m.sources) ? m.sources : [];
    const sid = sources.includes("hf") ? "hf" : (sources[0] ?? "hf");
    try {
      const d = await fetchMarketModelDetail(m.id, sid);
      if (!alive.current) return;
      if (d.local) setAskUninstall(d.local);
      else setInstallMsg({ text: t("local-llm.market.install.not-found", { name: m.name }), bad: true });
    } catch (e) {
      if (alive.current) setInstallMsg({ text: (e as Error).message, bad: true });
    }
  }

  async function doUninstall() {
    const l = askUninstall;
    if (!l) return;
    setUninstalling(true);
    try {
      const r = await uninstallMarketModel(l.name, freshKey());
      if (!alive.current) return;
      setAskUninstall(null);
      setInstallMsg({
        text: r.replayed
          ? t("local-llm.market.uninstall.accepted", { name: l.name, state: r.operation_state ?? "" })
          : t("local-llm.market.uninstall.done", {
              name: l.name,
              size: r.freed ?? l.size_human ?? t("local-llm.market.uninstall.space"),
            }),
      });
      await onAfterUninstall();
    } catch (e) {
      if (alive.current) setInstallMsg({ text: hostActionMessage(e, (e as Error).message) ?? "", bad: true });
    } finally {
      if (alive.current) setUninstalling(false);
    }
  }

  async function cancelTask(taskItem: MarketTask) {
    try {
      await cancelMarketTask(taskItem.task_id, freshKey());
      if (alive.current) setInstallMsg({ text: t("local-llm.market.cancel.done") });
      await pullTasks();
    } catch (e) {
      if (alive.current) setInstallMsg({ text: hostActionMessage(e, (e as Error).message) ?? "", bad: true });
    }
  }

  async function retryTask(taskItem: MarketTask) {
    setInstallMsg(null);
    setInstallError(null);
    setInstalling(true);
    try {
      await installMarketModel(taskItem.id, taskItem.source, taskItem.dir, freshKey());
      if (!alive.current) return;
      setInstallMsg({ text: t("local-llm.market.reinstall.started", { id: taskItem.id }) });
      await pullTasks();
    } catch (e) {
      if (alive.current) showInstallFailure(e);
    } finally {
      if (alive.current) setInstalling(false);
    }
  }

  return {
    askInstall,
    setAskInstall,
    installing,
    tasks,
    installMsg,
    setInstallMsg,
    installError,
    askUninstall,
    setAskUninstall,
    uninstalling,
    taskOf,
    doInstall,
    askUninstallFor,
    doUninstall,
    cancelTask,
    retryTask,
  };
}
