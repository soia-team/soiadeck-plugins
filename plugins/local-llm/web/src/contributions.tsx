import type { ReactNode } from "react";
import type { PluginRouteProps } from "@soiadeck/plugin-api-ts";
import { bindPluginCache } from "./cache/host";
import { bindHostRouter, go, readNavigationState } from "./state/host-router";
import { bindPlatform } from "./state/platform";
import { bindPlatformSlots } from "./state/platform-slots";
import { LlmModelSubNav } from "./components/LlmModelSubNav";
import {
  backToLlmModelsList,
  LlmNavigationProvider,
  openLlmModelSubPage,
  type LlmModelTab,
} from "./hooks/use-llm-navigation";
import { Chat } from "./pages/Chat/Chat";
import { Engines } from "./pages/Engines/Engines";
import { Logs } from "./pages/Logs/Logs";
import { Market } from "./pages/Market/Market";
import { MarketDetail } from "./pages/MarketDetail";
import { ModelDetail } from "./pages/ModelDetail/ModelDetail";
import { Models } from "./pages/Models/Models";
import { Router } from "./pages/Router/Router";

function inShell(page: ReactNode) {
  return <LlmNavigationProvider value={true}>{page}</LlmNavigationProvider>;
}

function bindHost(props: PluginRouteProps): void {
  bindPluginCache(props.host.cache);
  bindPlatformSlots(props.host.platformSlots ?? null);
  bindPlatform(props.host.platform ?? null);
  bindHostRouter(props);
}

function withHostCache(props: PluginRouteProps, page: ReactNode) {
  bindHost(props);
  return inShell(page);
}

function withModelSubNav(props: PluginRouteProps, active: LlmModelTab, arg: string, page: ReactNode) {
  return withHostCache(
    props,
    <>
      {arg ? <LlmModelSubNav active={active} arg={arg} onSelect={openLlmModelSubPage} /> : null}
      {page}
    </>,
  );
}

function pickDirectoryOf(props: PluginRouteProps) {
  return props.host.desktop.canPickDirectory ? props.host.desktop.pickDirectory : null;
}

export function PluginModelsPage(props: PluginRouteProps) {
  bindHost(props);
  const state = readNavigationState();
  const listRestore = state && "listRestore" in state ? state.listRestore : undefined;
  return withHostCache(
    props,
    <Models onOpen={openLlmModelSubPage} restoreState={listRestore} pickDirectory={pickDirectoryOf(props)} />,
  );
}

export function PluginMarketPage(props: PluginRouteProps) {
  return withHostCache(props, <Market />);
}

export function PluginEnginesPage(props: PluginRouteProps) {
  return withHostCache(props, <Engines pickDirectory={pickDirectoryOf(props)} />);
}

export function PluginRouterPage(props: PluginRouteProps) {
  return withHostCache(props, <Router />);
}

export function PluginModelDetailPage(props: PluginRouteProps) {
  const name = props.view.arg ?? "";
  return withModelSubNav(
    props,
    "detail",
    name,
    <ModelDetail key={name} name={name} onBack={backToLlmModelsList} onOpen={openLlmModelSubPage} />,
  );
}

export function PluginChatPage(props: PluginRouteProps) {
  const config = props.view.arg ?? "";
  return withModelSubNav(props, "chat", config, <Chat key={config} config={config} onBack={backToLlmModelsList} />);
}

export function PluginLogsPage(props: PluginRouteProps) {
  const model = props.view.arg ?? "";
  return withModelSubNav(props, "logs", model, <Logs key={model} model={model} onBack={backToLlmModelsList} />);
}

export function PluginMarketDetailPage(props: PluginRouteProps) {
  const arg = props.view.arg ?? "";
  return withHostCache(props, <MarketDetail key={arg} arg={arg} onBack={() => go("llm", "market")} />);
}
