import type {
  PluginNavigateOptions,
  PluginNavigationState,
  PluginNavigationTarget,
  PluginRouteProps,
} from "@soiadeck/plugin-api-ts";

type NavigateFn = PluginRouteProps["navigate"];
type GoFn = PluginRouteProps["go"];
type RouteStatePort = NonNullable<PluginRouteProps["host"]["routeState"]>;

let hostNavigateFn: NavigateFn | null = null;
let hostGoFn: GoFn | null = null;
let hostRouteStatePort: RouteStatePort | null = null;

export function bindHostRouter(props: Pick<PluginRouteProps, "navigate" | "go" | "host">): void {
  hostNavigateFn = props.navigate;
  hostGoFn = props.go;
  hostRouteStatePort = props.host.routeState ?? null;
}

export function navigate(target: PluginNavigationTarget, options?: PluginNavigateOptions): void {
  if (!hostNavigateFn) {
    throw new Error("Plugin host navigate is not injected before use");
  }
  hostNavigateFn(target, options);
}

export function go(page: string, sub?: string, arg?: string): void {
  if (!hostGoFn) {
    throw new Error("Plugin host go is not injected before use");
  }
  hostGoFn(page, sub, arg);
}

export function readNavigationState(): PluginNavigationState {
  if (!hostRouteStatePort) {
    throw new Error("Plugin host routeState port is not injected before use");
  }
  return hostRouteStatePort.read();
}
