import { useCallback, useState } from "react";
import { ApiError } from "@soiadeck/client-sdk-ts";
import { freshKey } from "@soiadeck/client-sdk-ts/host-action";
import { gatewayAction, rebindGateway } from "../api/gateway";
import type { RouterBindings, RouterInfo } from "@soiadeck/client-sdk-ts/types";
import { refreshPlatformSlot, useLazyPlatformSlot } from "../state/platform-slots";
import type { PluginT } from "../i18n";
import { localizeSentences } from "../lib/sentence";

const PROGRAM_CODE_RE = /^[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)+$/;

export const ROUTER_STATE_UNAVAILABLE_ERROR = new ApiError(
  "provider.router.state_unavailable",
  undefined,
  "provider.router.state_unavailable",
);

export type RouterVisualState = "run" | "stop" | "starting" | "stopping" | "err" | "busy" | "mismatch";
export type RouterActionKind = "start" | "stop" | "restart";
export type RouterConfirmKind = "restart" | "stop" | null;

export interface RouterActionNotice {
  readonly text: string;
  readonly status: "info" | "success";
}

function toSlotError(error: string | null): ApiError | null {
  if (!error) return null;
  if (PROGRAM_CODE_RE.test(error)) return new ApiError(error, undefined, error);
  return new ApiError(error, undefined, ROUTER_STATE_UNAVAILABLE_ERROR.code);
}

export function deriveRouterVisualState(
  router: RouterInfo | null,
  busy: RouterActionKind | null,
  hasError: boolean,
): RouterVisualState {
  if (busy === "start" || busy === "restart") return "starting";
  if (busy === "stop") return "stopping";
  if (!router) return hasError ? "err" : "stop";
  if (!router.running) return "stop";
  if (router.healthy === false) return "busy";
  if (router.compatible === false) return "mismatch";
  return "run";
}

export function useRouterController(t: PluginT) {
  const slot = useLazyPlatformSlot("router");
  const router = localizeSentences(slot.data, t);
  const [busy, setBusy] = useState<RouterActionKind | null>(null);
  const [confirm, setConfirm] = useState<RouterConfirmKind>(null);
  const [actionNotice, setActionNotice] = useState<RouterActionNotice | null>(null);
  const [actionError, setActionError] = useState<unknown>(null);
  const [bindOverride, setBindOverride] = useState<RouterBindings | null>(null);
  const [bindError, setBindError] = useState<unknown>(null);
  const [binding, setBinding] = useState(false);

  const slotError = toSlotError(slot.error);
  const visualState = deriveRouterVisualState(router, busy, slotError !== null);
  const bindings = bindOverride ?? router?.bindings ?? null;

  const refresh = useCallback(() => {
    setBindOverride(null);
    setBindError(null);
    void refreshPlatformSlot("router");
  }, []);

  const rebind = useCallback(async () => {
    setBinding(true);
    setBindError(null);
    try {
      const res = await rebindGateway();
      setBindOverride(res.bindings ?? null);
    } catch (error) {
      setBindError(error);
    } finally {
      setBinding(false);
    }
  }, []);

  const runtimeGeneration = router?.runtime_generation;
  const runAction = useCallback(
    async (action: RouterActionKind) => {
      setBusy(action);
      setConfirm(null);
      setActionError(null);
      setActionNotice({
        text: action === "stop" ? t("local-llm.gateway.act.stopping-msg") : t("local-llm.gateway.act.starting-msg"),
        status: "info",
      });
      try {
        const res = await gatewayAction(action, runtimeGeneration, freshKey());
        setBindOverride(null);
        setActionNotice({
          text:
            res.note ??
            (action === "stop"
              ? t("local-llm.gateway.act.stopped")
              : t("local-llm.gateway.act.ready", { pid: res.pid ?? "?" })),
          status: "success",
        });
      } catch (error) {
        setActionNotice(null);
        setActionError(error);
      } finally {
        await Promise.allSettled([refreshPlatformSlot("router"), refreshPlatformSlot("settings")]);
        setBusy(null);
      }
    },
    [runtimeGeneration, t],
  );

  const clearActionNotice = useCallback(() => setActionNotice(null), []);

  return {
    loading: slot.loading,
    router,
    slotError,
    visualState,
    busy,
    confirm,
    setConfirm,
    actionNotice,
    actionError,
    clearActionNotice,
    bindings,
    bindError,
    binding,
    refresh,
    rebind,
    runAction,
  };
}
