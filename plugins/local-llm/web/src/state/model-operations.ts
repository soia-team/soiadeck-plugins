import { useEffect, useState } from "react";
import { createStore, useStore } from "@soiadeck/cache-core-ts";
import {
  OperationFailed,
  OperationPollingCancelled,
  awaitOperation,
  listActiveOperations,
  type Operation,
} from "../api/plugin";
import type { ModelActionResult } from "../api/model-actions";
import {
  createOptimisticEntry,
  isActiveOpPhase,
  mergeServerActiveOperation,
  transitionOnAccepted,
  transitionOnFailure,
  transitionOnPoll,
  transitionOnSuccess,
  type ModelOpEntry,
  type ModelOpKind,
  type ServerActiveOp,
} from "../lib/model-lifecycle";
import { refreshModelsAfterAction } from "./store";

export const MODEL_OP_POLL_INTERVAL_MS = 1_000;

interface ModelOperationsSnapshot {
  byConfig: Record<string, ModelOpEntry>;
}

const operationsStore = createStore<ModelOperationsSnapshot>({ byConfig: {} });

interface ActivePollHandle {
  operationId: string;
  cancelled: boolean;
  generation: number;
}

const activePolls = new Map<string, ActivePollHandle>();
const settledListeners = new Set<(config: string, entry: ModelOpEntry, error?: unknown) => void>();
let pollSequence = 0;

function patchEntry(config: string, next: ModelOpEntry | null): void {
  const current = operationsStore.get().byConfig;
  if (next === null) {
    if (!(config in current)) return;
    const copy = { ...current };
    delete copy[config];
    operationsStore.set({ byConfig: copy });
    return;
  }
  operationsStore.set({ byConfig: { ...current, [config]: next } });
}

function notifySettled(config: string, entry: ModelOpEntry, error?: unknown): void {
  for (const listener of settledListeners) {
    listener(config, entry, error);
  }
}

export function subscribeModelOperationSettled(
  listener: (config: string, entry: ModelOpEntry, error?: unknown) => void,
): () => void {
  settledListeners.add(listener);
  return () => {
    settledListeners.delete(listener);
  };
}

export function getModelOperation(config: string | null | undefined): ModelOpEntry | null {
  if (!config) return null;
  return operationsStore.get().byConfig[config] ?? null;
}

export function beginOptimisticModelOp(config: string, name: string, kind: ModelOpKind): ModelOpEntry {
  cancelModelOpPoll(config);
  const entry = createOptimisticEntry(config, name, kind, Date.now());
  patchEntry(config, entry);
  return entry;
}

export function markModelOpAccepted(config: string, operationId: string, serverState: string): ModelOpEntry | null {
  const current = getModelOperation(config);
  if (!current) return null;
  const next = transitionOnAccepted(current, operationId, serverState);
  patchEntry(config, next);
  return next;
}

export function markModelOpFailed(
  config: string,
  errorMessage: string,
  errorCode: string | null = null,
): ModelOpEntry | null {
  const current = getModelOperation(config);
  if (!current) return null;
  const next = transitionOnFailure(current, Date.now(), errorMessage, errorCode);
  patchEntry(config, next);
  notifySettled(config, next);
  return next;
}

export function clearModelOperation(config: string | null | undefined): void {
  if (!config) return;
  cancelModelOpPoll(config);
  patchEntry(config, null);
}

export function cancelModelOpPoll(config: string): void {
  const handle = activePolls.get(config);
  if (handle) {
    handle.cancelled = true;
    activePolls.delete(config);
  }
}

export function cancelAllModelOpPolls(): void {
  for (const [config, handle] of activePolls) {
    handle.cancelled = true;
    activePolls.delete(config);
  }
}

export async function waitForModelOperation<R = ModelActionResult>(
  config: string,
  operationId: string,
  options?: {
    onErrorFormat?: (error: unknown) => { message: string; code: string | null };
  },
): Promise<{ status: "succeeded"; operation: Operation<R> } | { status: "failed"; error: unknown } | { status: "cancelled" }> {
  cancelModelOpPoll(config);
  const generation = ++pollSequence;
  const handle: ActivePollHandle = { operationId, cancelled: false, generation };
  activePolls.set(config, handle);
  const isCancelled = () => handle.cancelled || activePolls.get(config)?.generation !== generation;

  try {
    const operation = await awaitOperation<R>(operationId, {
      pollMs: MODEL_OP_POLL_INTERVAL_MS,
      isCancelled,
      onProgress: (progressOp) => {
        if (isCancelled()) return;
        const current = getModelOperation(config);
        if (!current) return;
        patchEntry(config, transitionOnPoll(current, progressOp.state));
      },
    });
    if (isCancelled()) return { status: "cancelled" };
    const resultObj = operation.result as ModelActionResult | null | undefined;
    const current = getModelOperation(config);
    if (current) {
      const done = transitionOnSuccess(current, Date.now(), {
        port: resultObj?.port ?? null,
        reassignedFromPort: resultObj?.reassigned_from_port ?? null,
      });
      patchEntry(config, done);
      notifySettled(config, done);
    }
    await refreshModelsAfterAction();
    return { status: "succeeded", operation };
  } catch (error) {
    if (error instanceof OperationPollingCancelled || isCancelled()) {
      return { status: "cancelled" };
    }
    const formatted = options?.onErrorFormat
      ? options.onErrorFormat(error)
      : {
          message: error instanceof OperationFailed ? (error.code ?? "operation.failed") : (error as Error).message,
          code: error instanceof OperationFailed ? (error.code ?? null) : null,
        };
    const current = getModelOperation(config);
    if (current) {
      const failed = transitionOnFailure(current, Date.now(), formatted.message, formatted.code);
      patchEntry(config, failed);
      notifySettled(config, failed, error);
    }
    await refreshModelsAfterAction();
    return { status: "failed", error };
  } finally {
    if (activePolls.get(config)?.generation === generation) {
      activePolls.delete(config);
    }
  }
}

function resumeServerOperation(
  config: string,
  name: string,
  serverOp: ServerActiveOp,
  onErrorFormat?: (error: unknown) => { message: string; code: string | null },
): void {
  const existing = getModelOperation(config);
  if (existing && existing.operationId === serverOp.operation_id && activePolls.has(config)) {
    return;
  }
  const merged = mergeServerActiveOperation(existing ?? undefined, serverOp, config, name, Date.now());
  if (!merged || !merged.operationId || !isActiveOpPhase(merged.phase)) return;
  patchEntry(config, merged);
  if (!activePolls.has(config)) {
    void waitForModelOperation(config, merged.operationId, { onErrorFormat });
  }
}

export function syncActiveOpsFromModels(
  models: ReadonlyArray<{ config?: string | null; name: string; active_operation?: ServerActiveOp | null }>,
  onErrorFormat?: (error: unknown) => { message: string; code: string | null },
): void {
  for (const model of models) {
    if (!model.config || !model.active_operation) continue;
    resumeServerOperation(model.config, model.name, model.active_operation, onErrorFormat);
  }
}

export async function hydrateActiveModelOperations(
  resolveName: (config: string) => string,
  onErrorFormat?: (error: unknown) => { message: string; code: string | null },
): Promise<void> {
  try {
    const reply = await listActiveOperations();
    for (const op of reply.operations ?? []) {
      if ((op.kind !== "model_start" && op.kind !== "model_stop") || !op.subject) continue;
      if (op.state !== "queued" && op.state !== "running") continue;
      resumeServerOperation(op.subject, resolveName(op.subject), op, onErrorFormat);
    }
  } catch {
    // Active operation hydration is best effort; the model list still reports runtime state.
  }
}

export function useModelOperations(): Record<string, ModelOpEntry> {
  return useStore(operationsStore).byConfig;
}

export function useModelOperation(config: string | null | undefined): ModelOpEntry | null {
  const byConfig = useModelOperations();
  if (!config) return null;
  return byConfig[config] ?? null;
}

/** Tick once per second only while at least one tracked operation is active. */
export function useActiveOpClock(hasActive: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!hasActive) return;
    setNow(Date.now());
    const id = setInterval(() => setNow(Date.now()), 1_000);
    return () => clearInterval(id);
  }, [hasActive]);
  return now;
}
