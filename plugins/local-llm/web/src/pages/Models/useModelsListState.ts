import { useEffect, useMemo, useRef, useState } from "react";
import type { PluginDetailListState } from "@soiadeck/plugin-api-ts";
import { usePluginMessages } from "../../i18n";
import { MODEL_STATE_LABEL_KEY } from "../../lib/model-state-badge";
import type { Model } from "../../types/dto";
import { fetchModelTokHistory } from "./api";

export type ModelsFilter = "all" | "running" | "idle" | "draft" | `engine:${string}`;

export type ModelTokSeriesMap = Record<string, Array<{ ts: number; tok_s: number }>>;

function collectEngines(models: readonly Model[]): string[] {
  const seen = new Set<string>();
  for (const m of models) {
    for (const e of m.engines_supported ?? []) seen.add(e);
    if (m.engine) seen.add(m.engine);
  }
  return [...seen].sort();
}

/** Find nearest scrollable ancestor container for page scroll persistence. */
function findScrollContainer(root: HTMLDivElement | null): HTMLElement | null {
  let node = root?.parentElement ?? null;
  while (node && node !== document.body) {
    if (node.scrollHeight > node.clientHeight) return node;
    node = node.parentElement;
  }
  return null;
}

/** Manage search/filter state, throughput series lookup, and scroll position restoration for Models page. */
export function useModelsListState({
  all,
  restoreState,
  onOpen,
}: {
  all: readonly Model[];
  restoreState?: PluginDetailListState;
  onOpen: (sub: "detail" | "chat" | "logs", name: string, listState?: PluginDetailListState) => void;
}) {
  const { t } = usePluginMessages();
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<ModelsFilter>("all");
  const pageRef = useRef<HTMLDivElement>(null);
  const restored = useRef(false);
  const [tok, setTok] = useState<ModelTokSeriesMap>({});

  useEffect(() => {
    if (!restoreState || restored.current) return;
    restored.current = true;
    setQ(restoreState.query);
    setFilter(restoreState.filter as ModelsFilter);
    requestAnimationFrame(() => {
      const container = findScrollContainer(pageRef.current);
      if (container) container.scrollTop = restoreState.scrollTop;
      else window.scrollTo({ top: restoreState.scrollTop, behavior: "auto" });
    });
  }, [restoreState]);

  const nameKey = all.map((m) => m.name).join(",");
  useEffect(() => {
    if (!nameKey) return;
    fetchModelTokHistory(nameKey)
      .then((r) => setTok(r.series ?? {}))
      .catch(() => {});
  }, [nameKey]);

  const list = useMemo(() => {
    const kw = q.trim().toLocaleLowerCase("zh-CN");
    return all
      .filter((m) => {
        if (filter.startsWith("engine:")) {
          const e = filter.slice(7);
          return m.engines_supported?.includes(e) || m.engine === e;
        }
        if (filter === "running") return !!m.running;
        if (filter === "idle") return !m.running;
        if (filter === "draft") return m.asset_role === "draft" || m.running?.role === "draft";
        return true;
      })
      .filter(
        (m) =>
          !kw ||
          [
            m.name,
            m.engine,
            m.usage,
            m.format,
            m.format_traits,
            m.accel,
            m.machine_fit?.label,
            t(MODEL_STATE_LABEL_KEY[m.state]),
          ].some((f) => f && String(f).toLocaleLowerCase("zh-CN").includes(kw)),
      )
      .sort((a, b) => (b.running ? 1 : 0) - (a.running ? 1 : 0) || (b.size_bytes || 0) - (a.size_bytes || 0));
  }, [all, q, filter, t]);

  const runningCount = all.filter((m) => m.running).length;
  const draftCount = all.filter((m) => m.asset_role === "draft" || m.running?.role === "draft").length;
  const engines = useMemo(() => collectEngines(all), [all]);

  const openPage = (sub: "detail" | "chat" | "logs", name: string) => {
    const scrollTop = findScrollContainer(pageRef.current)?.scrollTop ?? window.scrollY;
    onOpen(sub, name, { query: q, filter, scrollTop });
  };

  const clearFilter = () => {
    setQ("");
    setFilter("all");
  };

  return {
    q,
    setQ,
    filter,
    setFilter,
    pageRef,
    tok,
    list,
    runningCount,
    draftCount,
    engines,
    openPage,
    clearFilter,
  };
}
