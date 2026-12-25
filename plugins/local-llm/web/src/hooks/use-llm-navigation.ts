import { createContext, useContext, type ComponentProps } from "react";
import type { PluginDetailListState } from "@soiadeck/plugin-api-ts";
import { Tabs } from "@soiadeck/ui-system-ts";
import { go, navigate, readNavigationState } from "../state/host-router";
import { useModelsSlot } from "../state/store";
import type { PluginT } from "../i18n";
import type { Model, ModelsResponse } from "../types/dto";

const LlmNavigationInShell = createContext(false);
export const LlmNavigationProvider = LlmNavigationInShell.Provider;

export type LlmPageTab = "installed" | "market" | "engines" | "router";
export type LlmModelTab = "detail" | "chat" | "logs";

const LLM_MODELS_LIST_TARGET = { page: "llm", sub: "installed" } as const;

export interface ResolvedLlmModelTarget {
  readonly model: Model | undefined;
  readonly displayName: string;
  readonly titlePath: string;
  readonly detailArg: string;
  readonly chatArg: string;
  readonly logsArg: string;
  readonly canOpenChat: boolean;
}

export function readLlmDetailReturn(): PluginDetailListState | undefined {
  const state = readNavigationState();
  return state && "detailReturn" in state && state.detailReturn.page === "llm"
    ? state.detailReturn.listState
    : undefined;
}

export function openLlmModelSubPage(sub: LlmModelTab, arg: string, listState?: PluginDetailListState): void {
  const inherited = listState ?? readLlmDetailReturn();
  navigate(
    { page: "llm", sub, arg },
    inherited ? { state: { detailReturn: { page: "llm", listState: inherited } } } : undefined,
  );
}

export function backToLlmModelsList(): void {
  const listState = readLlmDetailReturn();
  navigate(
    LLM_MODELS_LIST_TARGET,
    listState ? { replace: true, state: { listRestore: listState } } : { replace: true, state: null },
  );
}

export function resolveLlmModelTarget(
  data: ModelsResponse | null | undefined,
  active: LlmModelTab,
  routeArg: string,
): ResolvedLlmModelTarget {
  const models = Array.isArray(data?.models) ? data.models : [];
  const model =
    active === "chat"
      ? (models.find((item) => item?.config === routeArg) ?? models.find((item) => item?.name === routeArg))
      : (models.find((item) => item?.name === routeArg) ?? models.find((item) => item?.config === routeArg));
  const displayName = model?.name || routeArg;
  const titlePath = model?.path_display || model?.path || displayName;
  const detailArg = model?.name || routeArg;
  const logsArg = model?.name || routeArg;
  const chatArg = model?.config || routeArg;
  const canOpenChat = active === "chat" || Boolean(model?.running && model?.config);
  return {
    model,
    displayName,
    titlePath,
    detailArg,
    chatArg,
    logsArg,
    canOpenChat,
  };
}

export function useResolvedLlmModelTarget(active: LlmModelTab, routeArg: string): ResolvedLlmModelTarget {
  const models = useModelsSlot();
  return resolveLlmModelTarget(models.data, active, routeArg);
}

function openLlmTab(value: string): void {
  if (value === "installed") go("llm");
  else go("llm", value);
}

export function useLlmPageTabs(active: LlmPageTab, t: PluginT): ComponentProps<typeof Tabs> | null {
  const inShell = useContext(LlmNavigationInShell);
  if (inShell) return null;
  return {
    items: [
      { value: "installed", label: t("local-llm.tabs.installed") },
      { value: "market", label: t("local-llm.tabs.market") },
      { value: "engines", label: t("local-llm.tabs.engines") },
      { value: "router", label: t("local-llm.tabs.router") },
    ],
    value: active,
    onChange: openLlmTab,
    tier: "board-underline",
    pattern: "tabs",
    label: t("local-llm.tabs.label"),
  };
}
