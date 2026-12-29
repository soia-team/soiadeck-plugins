import { useEffect, useRef, useState } from "react";
import { StickyHostActionKey, freshKey } from "@soiadeck/client-sdk-ts/host-action";
import { ApiError } from "@soiadeck/client-sdk-ts";
import { rebindGateway } from "../../api/gateway";
import type { RouterBindings } from "@soiadeck/client-sdk-ts/types";
import { setModelTrustRemoteCode, submitStartModel, submitStopModel, testModel, type ModelActionResult } from "../../api/model-actions";
import { usePluginMessages, type PluginT } from "../../i18n";
import {
  beginOptimisticModelOp,
  clearModelOperation,
  hydrateActiveModelOperations,
  markModelOpAccepted,
  markModelOpFailed,
  subscribeModelOperationSettled,
  syncActiveOpsFromModels,
  useActiveOpClock,
  useModelOperation,
  waitForModelOperation,
} from "../../state/model-operations";
import { refreshPlatformSlot, useLazyPlatformSlot } from "../../state/platform-slots";
import { refreshModelsAfterAction } from "../../state/store";
import {
  formatElapsedSeconds,
  isActiveOpPhase,
  isAnyModelBusy,
  isStartTransitionActive,
  isStopTransitionActive,
} from "../../lib/model-lifecycle";
import type { Model } from "../../types/dto";
import { fetchModelDetail, fetchModelHistory } from "./api";
import { deriveModelDetailView } from "./model-detail-format";
import {
  HISTORY_INCOMPLETE,
  historyErrorCode,
  historyNoticeText,
  lookupGatewayBinding,
  readHistoryPayload,
} from "./payload";
import type { ModelHistoryResponse } from "./types";
import { failureText, localizeSentences } from "../../lib/sentence";
import { rejectedConflict, sharedNames, type ServiceConfirm } from "../../lib/shared-service";

export type ModelDetailActionMsg = {
  text: string;
  bad?: boolean;
  logModel?: string;
  retryKind?: "start" | "stop" | "test";
} | null;

function useModelDetailActions({
  name,
  detail,
  setDetail,
  reload,
  setActMsg,
  t,
}: {
  name: string;
  detail: Model | null;
  setDetail: (detail: Model | null) => void;
  reload: (force?: boolean) => void;
  setActMsg: (msg: ModelDetailActionMsg) => void;
  t: PluginT;
}) {
  const [confirmStop, setConfirmStop] = useState(false);
  const [sharedConfirm, setSharedConfirm] = useState<ServiceConfirm | null>(null);
  const [trustBusy, setTrustBusy] = useState(false);
  const [trustConfirmOpen, setTrustConfirmOpen] = useState(false);
  const [bind, setBind] = useState<RouterBindings | null>(null);
  const [binding, setBinding] = useState(false);
  // Sticky key lets retries after a 240s post timeout replay the same start operation.
  const startKey = useRef(new StickyHostActionKey());
  const routerSlot = useLazyPlatformSlot("router");
  const aliveRef = useRef(true);
  const tRef = useRef(t);
  tRef.current = t;
  const reloadRef = useRef(reload);
  reloadRef.current = reload;

  const cfg = detail?.config;
  const op = useModelOperation(cfg);
  const starting = isStartTransitionActive(op, detail?.state ?? "", detail?.active_operation);
  const stopping = isStopTransitionActive(op, detail?.active_operation);
  const testing = Boolean(op && op.kind === "test" && isActiveOpPhase(op.phase));
  const busy: "test" | "start" | "stop" | null = starting ? "start" : stopping ? "stop" : testing ? "test" : null;
  const nowMs = useActiveOpClock(busy !== null);
  const effectiveBind = bind ?? routerSlot.data?.bindings ?? null;
  const gateway = lookupGatewayBinding(effectiveBind, { config: detail?.config, path: detail?.path });

  const errorFormat = (error: unknown) => ({
    message: failureText(error, tRef.current),
    code: error instanceof ApiError ? (error.code ?? null) : null,
  });

  useEffect(() => {
    aliveRef.current = true;
    const unsub = subscribeModelOperationSettled((settledConfig, entry) => {
      if (!aliveRef.current || !cfg || settledConfig !== cfg) return;
      if (entry.phase === "succeeded") {
        if (entry.kind === "start") {
          setActMsg({
            text:
              entry.reassignedFromPort != null && entry.port != null
                ? tRef.current("local-llm.model-detail.msg.started-reassigned", {
                    name,
                    old_port: entry.reassignedFromPort,
                    port: entry.port,
                  })
                : entry.summaryText || tRef.current("local-llm.model-detail.msg.started", { name }),
          });
        } else if (entry.kind === "stop") {
          setActMsg({
            text: entry.summaryText || tRef.current("local-llm.model-detail.msg.stopped", { name }),
          });
        }
      } else if (entry.phase === "failed" && entry.errorMessage) {
        setActMsg({
          text: entry.errorMessage,
          bad: true,
          logModel: entry.logModel ?? undefined,
          retryKind: entry.kind,
        });
      }
      reloadRef.current();
      void refreshModelsAfterAction();
      void refreshPlatformSlot("router");
    });
    return () => {
      aliveRef.current = false;
      unsub();
    };
  }, [cfg, name, setActMsg]);

  useEffect(() => {
    if (!detail) return;
    if (detail.config && detail.active_operation) {
      syncActiveOpsFromModels([detail], errorFormat);
    } else if (detail.config) {
      void hydrateActiveModelOperations((subject) => (subject === detail.config ? detail.name : subject), errorFormat);
    }
  }, [detail]);

  async function runTest() {
    if (!cfg || isAnyModelBusy(op, detail?.state ?? "", detail?.active_operation)) return;
    beginOptimisticModelOp(cfg, name, "test");
    setActMsg({ text: t("local-llm.model-detail.msg.testing", { name }) });
    try {
      const r = localizeSentences(await testModel(cfg, freshKey()), t);
      clearModelOperation(cfg);
      if (!aliveRef.current) return;
      setActMsg(
        r.ok
          ? {
              text:
                t("local-llm.model-detail.msg.test-passed", { ttft: r.ttft_ms ?? "?" }) +
                (r.tok_s ? t("local-llm.model-detail.msg.test-passed-rate", { rate: r.tok_s.toFixed(1) }) : ""),
            }
          : {
              text: t("local-llm.model-detail.msg.test-failed", {
                error: r.error ?? t("local-llm.model-detail.msg.unknown-reason"),
              }),
              bad: true,
              retryKind: "test",
            },
      );
    } catch (e) {
      clearModelOperation(cfg);
      if (aliveRef.current) setActMsg({ text: failureText(e, t), bad: true, retryKind: "test" });
    } finally {
      reload();
    }
  }

  async function rebind() {
    if (!detail?.running) {
      setActMsg({ text: t("local-llm.detail.router.need-running") });
      return;
    }
    setBinding(true);
    try {
      const r = await rebindGateway();
      const nextBindings = r.bindings ?? null;
      setBind(nextBindings);
      void refreshPlatformSlot("router");
      const nextGateway = lookupGatewayBinding(nextBindings, { config: detail.config, path: detail.path });
      if (nextGateway.kind === "bound") {
        setActMsg({
          text: t("local-llm.detail.router.attached-msg", {
            name,
            port: nextGateway.port ?? routerSlot.data?.port ?? "—",
          }),
        });
      }
    } catch (e) {
      setBind({
        rows: [],
        bound_count: 0,
        scan_ports: [],
        scan_source: null,
        router_running: false,
        error: (e as Error).message,
      });
    } finally {
      setBinding(false);
    }
  }

  async function act(kind: "start" | "stop", acknowledged?: string[], options?: { reassignPort?: boolean }) {
    if (!cfg || isAnyModelBusy(op, detail?.state ?? "", detail?.active_operation)) return;
    const atRisk = sharedNames(detail?.service);
    // A stop whose effect is unclear is explained first, like one that takes other models with it.
    const unclear = kind === "stop" && (detail?.service?.shared === null || detail?.service?.unknown_process === true);
    if (!acknowledged && !options?.reassignPort && (atRisk.length > 0 || unclear)) {
      const isSharedProc = detail?.service?.shared_process === true;
      setConfirmStop(false);
      setSharedConfirm({
        name,
        kind,
        others: atRisk,
        port: detail?.service?.port ?? detail?.port ?? null,
        conflictKind: isSharedProc ? "shared_service" : "port_conflict",
        canReassignPort: kind === "start" && !isSharedProc && detail?.engine !== "omlx",
      });
      return;
    }
    const agreed = acknowledged ?? [];
    beginOptimisticModelOp(cfg, name, kind);
    setConfirmStop(false);
    setSharedConfirm(null);
    setActMsg({
      text:
        kind === "start"
          ? t("local-llm.model-detail.msg.starting", { name })
          : t("local-llm.model-detail.msg.stopping", { name }),
    });
    try {
      const accepted =
        kind === "start"
          ? await submitStartModel(
              cfg,
              agreed,
              startKey.current.headers(`${cfg}:${agreed.join()}:${options?.reassignPort ? "rp" : ""}`),
              options,
            )
          : await submitStopModel(cfg, detail?.runtime_generation, agreed, freshKey());
      markModelOpAccepted(cfg, accepted.operation_id, accepted.state);
      if (aliveRef.current && kind === "start" && accepted.state === "queued") {
        setActMsg({ text: t("local-llm.model-detail.msg.queued", { name }) });
      }
      const outcome = await waitForModelOperation<ModelActionResult>(cfg, accepted.operation_id, {
        onErrorFormat: errorFormat,
      });
      if (outcome.status === "succeeded") {
        if (kind === "start") startKey.current.release();
        const r = outcome.operation.result;
        if (aliveRef.current) {
          if (kind === "start") {
            setActMsg({
              text:
                r?.reassigned_from_port != null && r?.port != null
                  ? t("local-llm.model-detail.msg.started-reassigned", {
                      name,
                      old_port: r.reassigned_from_port,
                      port: r.port,
                    })
                  : r?.output?.trim().split("\n").pop() || t("local-llm.model-detail.msg.started", { name }),
            });
          } else {
            setActMsg({
              text: r?.output?.trim().split("\n").pop() || t("local-llm.model-detail.msg.stopped", { name }),
            });
          }
        }
      } else if (outcome.status === "failed") {
        if (kind === "start") startKey.current.fail(outcome.error);
      }
    } catch (e) {
      if (kind === "start") startKey.current.fail(e);
      const conflict = rejectedConflict(e);
      if (conflict) {
        clearModelOperation(cfg);
        setSharedConfirm({
          name,
          kind,
          others: conflict.others,
          port: conflict.port,
          conflictKind: conflict.conflictKind,
          canReassignPort: conflict.canReassignPort,
        });
        setActMsg(null);
      } else {
        const message = failureText(e, t);
        markModelOpFailed(cfg, message, e instanceof ApiError ? (e.code ?? null) : null);
        if (aliveRef.current) {
          setActMsg({
            text: message,
            bad: true,
            logModel: kind === "start" ? name : undefined,
            retryKind: kind,
          });
        }
      }
    }
  }

  async function applyTrustChange(enabled: boolean, confirmed: boolean) {
    if (!detail) return;
    setTrustBusy(true);
    setActMsg({ text: t("local-llm.model-detail.trust.msg-updating", { name }) });
    try {
      const res = await setModelTrustRemoteCode(
        { name: detail.name, enabled, high_risk_confirmed: confirmed },
        freshKey(),
      );
      if (res.model) setDetail(res.model);
      setTrustConfirmOpen(false);
      setActMsg({
        text: t(enabled ? "local-llm.model-detail.trust.msg-enabled" : "local-llm.model-detail.trust.msg-disabled", {
          name,
        }),
      });
    } catch (e) {
      setActMsg({ text: failureText(e, t), bad: true });
    } finally {
      setTrustBusy(false);
      reload();
    }
  }

  function onToggleTrust(checked: boolean) {
    if (trustBusy || !detail) return;
    if (checked) {
      setTrustConfirmOpen(true);
      return;
    }
    void applyTrustChange(false, false);
  }

  function onConfirmTrust() {
    if (trustBusy) return;
    void applyTrustChange(true, true);
  }

  function onCancelTrust() {
    if (!trustBusy) setTrustConfirmOpen(false);
  }

  const elapsedSec =
    op && isActiveOpPhase(op.phase)
      ? formatElapsedSeconds(op.startedAt, nowMs)
      : detail?.active_operation?.started_at
        ? formatElapsedSeconds(detail.active_operation.started_at * 1000, nowMs)
        : null;

  return {
    op,
    elapsedSec,
    busy,
    confirmStop,
    setConfirmStop,
    sharedConfirm,
    setSharedConfirm,
    trustBusy,
    trustConfirmOpen,
    setTrustConfirmOpen,
    onToggleTrust,
    onConfirmTrust,
    onCancelTrust,
    binding,
    gateway,
    routerProbing: routerSlot.loading && !effectiveBind,
    routerPort: routerSlot.data?.port ?? null,
    runTest,
    rebind,
    act,
  };
}

export function useModelDetail(name: string) {
  const { t, locale } = usePluginMessages();
  const [detail, setDetail] = useState<Model | null>(null);
  const [detailFailure, setDetailFailure] = useState<{
    requestKey: string;
    error: string | null;
    unauthorized: boolean;
  } | null>(null);
  const [loadedDetailRequestKey, setLoadedDetailRequestKey] = useState<string | null>(null);
  const [hist, setHist] = useState<ModelHistoryResponse | null>(null);
  const [histError, setHistError] = useState<{ requestKey: string; error: string | null } | null>(null);
  const [hours, setHours] = useState(6);
  const [reloadRequest, setReloadRequest] = useState({ id: 0, force: false });
  const [actMsg, setActMsg] = useState<ModelDetailActionMsg>(null);
  const [refreshedAt, setRefreshedAt] = useState<number | null>(null);

  const detailRequestKey = `${name}:${reloadRequest.id}`;
  const historyRequestKey = `${detailRequestKey}:${hours}`;
  const loading = loadedDetailRequestKey !== detailRequestKey;
  const rescanning = reloadRequest.force && loading;
  const currentDetailFailure = detailFailure?.requestKey === detailRequestKey ? detailFailure : null;
  const detailErr = currentDetailFailure?.error ?? null;
  const unauthorized = currentDetailFailure?.unauthorized ?? false;
  const histErr = histError?.requestKey === historyRequestKey ? histError.error : null;
  const visibleActMsg =
    reloadRequest.force && loading ? { text: t("local-llm.model-detail.msg.rescanning", { name }) } : actMsg;

  useEffect(() => {
    let dead = false;
    const force = reloadRequest.force;
    fetchModelDetail(name, force)
      .then((d) => {
        if (!dead) {
          setDetail(d);
          setDetailFailure({ requestKey: detailRequestKey, error: null, unauthorized: false });
          if (force) {
            setActMsg({ text: t("local-llm.model-detail.msg.rescan-done", { name }) });
            setRefreshedAt(Date.now());
          }
        }
      })
      .catch((e) => {
        if (!dead) {
          setDetailFailure({
            requestKey: detailRequestKey,
            error: (e as Error).message,
            unauthorized: e instanceof ApiError && (e.status === 401 || e.status === 403),
          });
        }
      })
      .finally(() => {
        if (!dead) setLoadedDetailRequestKey(detailRequestKey);
      });
    return () => {
      dead = true;
    };
    // `t` is recreated per render; omit from deps so locale callback reference does not retrigger fetch.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [name, reloadRequest, detailRequestKey]);

  useEffect(() => {
    let dead = false;
    fetchModelHistory(name, hours)
      .then((h) => {
        if (!dead) {
          setHist(h);
          setHistError({ requestKey: historyRequestKey, error: null });
        }
      })
      .catch((e) => {
        if (!dead) {
          // Clear stale history on failure instead of displaying data from another window.
          setHist(null);
          setHistError({ requestKey: historyRequestKey, error: (e as Error).message });
        }
      });
    return () => {
      dead = true;
    };
  }, [name, hours, reloadRequest.id, historyRequestKey]);

  const histPayload = readHistoryPayload(hist);
  const histData = histPayload.kind === "data" ? localizeSentences(histPayload.data, t) : null;
  const historyCode = historyErrorCode(histPayload);
  const historyError = historyCode ? new ApiError(historyCode, 200, historyCode) : null;
  const histNoticeRaw =
    histErr ??
    (historyError ? t("local-llm.model-detail.history.temporarily-unavailable") : historyNoticeText(histPayload));
  const histNotice =
    histNoticeRaw === HISTORY_INCOMPLETE ? t("local-llm.model-detail.history.payload-incomplete") : histNoticeRaw;

  const reload = (force = false) => {
    setReloadRequest((current) => ({ id: current.id + 1, force }));
  };

  const actions = useModelDetailActions({ name, detail, setDetail, reload, setActMsg, t });
  const said = localizeSentences(detail, t);
  const view = deriveModelDetailView(said, histData, hours, t, locale);
  const effectiveActMsg: ModelDetailActionMsg =
    visibleActMsg ??
    (actions.busy === "start" && actions.elapsedSec !== null
      ? {
          text:
            actions.op?.phase === "queued"
              ? t("local-llm.model-detail.msg.queued", { name })
              : t("local-llm.model-detail.msg.loading-elapsed", { name, seconds: actions.elapsedSec }),
        }
      : actions.busy === "stop" && actions.elapsedSec !== null
        ? { text: t("local-llm.model-detail.msg.stopping-elapsed", { name, seconds: actions.elapsedSec }) }
        : actions.op?.phase === "failed" && actions.op.errorMessage
          ? {
              text: actions.op.errorMessage,
              bad: true,
              logModel: actions.op.logModel ?? undefined,
              retryKind: actions.op.kind,
            }
          : null);

  const dismissActMsg = () => {
    setActMsg(null);
    if (actions.op?.phase === "failed" && detail?.config) {
      clearModelOperation(detail.config);
    }
  };

  return {
    t,
    locale,
    detail: said,
    loading,
    rescanning,
    refreshedAt,
    detailErr,
    unauthorized,
    histErr,
    histData,
    historyError,
    histNotice,
    hours,
    setHours,
    visibleActMsg: effectiveActMsg,
    setActMsg,
    dismissActMsg,
    reload,
    ...actions,
    ...view,
  };
}
