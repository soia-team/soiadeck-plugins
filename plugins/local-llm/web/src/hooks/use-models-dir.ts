import { useEffect, useRef, useState } from "react";
import { ApiError } from "@soiadeck/client-sdk-ts";
import { fetchModelsDirInfo, saveModelsDir } from "../api/models-dir";
import type { PluginT } from "../i18n";
import type { DirDup, DirProbe, ModelsDirInfo } from "../types/dto";

export interface DirRow {
  path: string;
  origin: string | null;
  probe: DirProbe | null;
}

export interface DirMsg {
  text: string;
  bad?: boolean;
  reload?: boolean;
}

export interface DirsSavePlanResult {
  save: string[];
  skippedAuto: string[];
}

export function useModelsDir<TPlan extends DirsSavePlanResult>({
  t,
  tailPath,
  planSave,
}: {
  t: PluginT;
  tailPath: (path: string) => string;
  planSave: (rows: DirRow[], originDirs: string[], defaultDir: string, sourceIsDefault: boolean) => TPlan;
}) {
  const [info, setInfo] = useState<ModelsDirInfo | null>(null);
  const [rows, setRows] = useState<DirRow[]>([]);
  const [baseVersion, setBaseVersion] = useState<number | null>(null);
  const [dups, setDups] = useState<DirDup[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<DirMsg | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const commandRef = useRef<{ key: string; signature: string } | null>(null);

  function applyInfo(d: ModelsDirInfo) {
    setInfo(d);
    setRows(d.dirs.map((p, i) => ({ path: p, origin: p, probe: d.probes?.[i] ?? null })));
    setBaseVersion(d.version);
    setDups(d.duplicates ?? []);
    commandRef.current = null;
  }

  async function reload() {
    applyInfo(await fetchModelsDirInfo());
  }

  useEffect(() => {
    let alive = true;
    fetchModelsDirInfo()
      .then((d) => {
        if (alive) applyInfo(d);
      })
      .catch((e) => {
        if (alive) setLoadErr((e as Error).message);
      });
    return () => {
      alive = false;
    };
  }, []);

  const plan = info ? planSave(rows, info.dirs, info.default, info.source === "default") : null;
  const edited =
    !!info &&
    (JSON.stringify(rows.map((r) => r.path.trim()).filter(Boolean)) !== JSON.stringify(info.dirs) ||
      rows.some((r) => r.origin === null && r.path.trim() !== ""));
  const dirty = edited;
  const locked = !!info?.shadowed_by_env;
  const changed = !!info && JSON.stringify(rows.map((r) => r.path)) !== JSON.stringify(info.active_dirs);

  function setPath(i: number, v: string) {
    setRows((rs) => rs.map((r, k) => (k === i ? { ...r, path: v, probe: null } : r)));
    commandRef.current = null;
  }

  function addRow() {
    commandRef.current = null;
    setRows((rs) => [...rs, { path: "", origin: null, probe: null }]);
  }

  function removeRow(i: number) {
    commandRef.current = null;
    setRows((rs) => rs.filter((_, k) => k !== i));
  }

  function resetRows() {
    commandRef.current = null;
    setRows([]);
  }

  function keepAutoDiscovered() {
    const keep = new Set(plan?.skippedAuto ?? []);
    if (keep.size === 0) return;
    setRows((rs) => rs.map((r) => (keep.has(r.path.trim()) ? { ...r, origin: null } : r)));
    commandRef.current = null;
  }

  async function probeOne(i: number) {
    const p = rows[i]?.path.trim();
    if (!p) return;
    setBusy(`probe:${i}`);
    setMsg({ text: t("local-llm.manage-dir.msg.probing", { path: p }) });
    try {
      const d = await fetchModelsDirInfo(p);
      const pr = d.probe!;
      setRows((rs) => rs.map((r, k) => (k === i ? { ...r, probe: pr } : r)));
      setMsg(
        pr.error
          ? { text: t("local-llm.manage-dir.msg.probe-failed", { error: pr.error }), bad: true }
          : {
              text:
                t("local-llm.manage-dir.msg.probed", { count: pr.count }) +
                (pr.count ? "" : t("local-llm.manage-dir.msg.probed-empty")),
            },
      );
    } catch (e) {
      setMsg({ text: t("local-llm.manage-dir.msg.scan-failed", { error: (e as Error).message }), bad: true });
    } finally {
      setBusy(null);
    }
  }

  async function save() {
    if (!info || !plan) return;
    const dirs = plan.save;
    const signature = JSON.stringify(dirs);
    setBusy("save");
    setMsg({ text: t("local-llm.manage-dir.msg.saving") });
    try {
      if (info.degraded || baseVersion === null) throw new ApiError(t("local-llm.manage-dir.degraded"));
      let command = commandRef.current;
      if (!command || command.signature !== signature) {
        command = { key: crypto.randomUUID(), signature };
        commandRef.current = command;
      }
      await saveModelsDir(dirs, baseVersion, command.key);
      await reload();
      const skipped =
        plan.skippedAuto.length > 0
          ? t("local-llm.manage-dir.msg.saved-skipped", {
              count: plan.skippedAuto.length,
              dirs: plan.skippedAuto.map(tailPath).join(t("local-llm.common.list-separator")),
            })
          : "";
      setMsg({ text: t("local-llm.manage-dir.msg.saved", { count: dirs.length, skipped }) });
    } catch (e) {
      if (e instanceof ApiError && e.code === "conflict.expected_version") {
        commandRef.current = null;
        setMsg({ text: t("local-llm.manage-dir.msg.conflict"), bad: true, reload: true });
      } else {
        setMsg({ text: t("local-llm.manage-dir.msg.save-failed", { error: (e as Error).message }), bad: true });
      }
    } finally {
      setBusy(null);
    }
  }

  function retryReload() {
    setBusy("reload");
    reload()
      .then(() => setMsg(null))
      .catch((e) =>
        setMsg({
          text: t("local-llm.manage-dir.reload.failed", { error: (e as Error).message }),
          bad: true,
        }),
      )
      .finally(() => setBusy(null));
  }

  return {
    info,
    rows,
    dups,
    busy,
    msg,
    loadErr,
    plan,
    dirty,
    locked,
    changed,
    setPath,
    addRow,
    removeRow,
    resetRows,
    keepAutoDiscovered,
    probeOne,
    save,
    retryReload,
    clearMsg: () => setMsg(null),
  };
}
