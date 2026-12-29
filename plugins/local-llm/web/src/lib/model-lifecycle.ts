export type ModelOpKind = "start" | "stop" | "test";

export type ModelOpPhase = "starting" | "queued" | "loading" | "stopping" | "testing" | "succeeded" | "failed";

export interface ModelOpEntry {
  config: string;
  name: string;
  kind: ModelOpKind;
  phase: ModelOpPhase;
  operationId: string | null;
  startedAt: number;
  finishedAt: number | null;
  errorMessage: string | null;
  errorCode: string | null;
  logModel: string | null;
  reassignedFromPort?: number | null;
  port?: number | null;
  summaryText?: string | null;
}

export interface ServerActiveOp {
  operation_id: string;
  kind: string;
  state: string;
  created_at?: number | null;
  started_at?: number | null;
}

export type EffectiveModelState =
  | "starting"
  | "stopping"
  | "loading"
  | "downloading"
  | "checking"
  | "referenced"
  | "running"
  | "stopped"
  | "unknown";

export function isActiveOpPhase(phase: ModelOpPhase | null | undefined): boolean {
  return (
    phase === "starting" ||
    phase === "queued" ||
    phase === "loading" ||
    phase === "stopping" ||
    phase === "testing"
  );
}

export function createOptimisticEntry(
  config: string,
  name: string,
  kind: ModelOpKind,
  nowMs: number,
): ModelOpEntry {
  return {
    config,
    name,
    kind,
    phase: kind === "start" ? "starting" : kind === "stop" ? "stopping" : "testing",
    operationId: null,
    startedAt: nowMs,
    finishedAt: null,
    errorMessage: null,
    errorCode: null,
    logModel: null,
    reassignedFromPort: null,
    port: null,
    summaryText: null,
  };
}

export function transitionOnAccepted(
  entry: ModelOpEntry,
  operationId: string,
  serverState: string,
): ModelOpEntry {
  let nextPhase: ModelOpPhase = entry.phase;
  if (entry.kind === "start") {
    nextPhase = serverState === "running" ? "loading" : "queued";
  } else if (entry.kind === "stop") {
    nextPhase = "stopping";
  } else {
    nextPhase = "testing";
  }
  return {
    ...entry,
    operationId,
    phase: nextPhase,
  };
}

export function transitionOnPoll(entry: ModelOpEntry, serverState: string): ModelOpEntry {
  if (serverState === "succeeded") {
    return {
      ...entry,
      phase: "succeeded",
    };
  }
  if (serverState === "failed" || serverState === "interrupted") {
    return {
      ...entry,
      phase: "failed",
    };
  }
  if (entry.kind === "start") {
    return {
      ...entry,
      phase: serverState === "running" ? "loading" : "queued",
    };
  }
  return {
    ...entry,
    phase: entry.kind === "stop" ? "stopping" : "testing",
  };
}

export function transitionOnSuccess(
  entry: ModelOpEntry,
  nowMs: number,
  extra?: { port?: number | null; reassignedFromPort?: number | null; summaryText?: string | null },
): ModelOpEntry {
  return {
    ...entry,
    phase: "succeeded",
    finishedAt: nowMs,
    errorMessage: null,
    errorCode: null,
    logModel: null,
    port: extra?.port ?? entry.port ?? null,
    reassignedFromPort: extra?.reassignedFromPort ?? entry.reassignedFromPort ?? null,
    summaryText: extra?.summaryText ?? entry.summaryText ?? null,
  };
}

export function transitionOnFailure(
  entry: ModelOpEntry,
  nowMs: number,
  errorMessage: string,
  errorCode: string | null = null,
): ModelOpEntry {
  return {
    ...entry,
    phase: "failed",
    finishedAt: nowMs,
    errorMessage,
    errorCode,
    logModel: entry.kind === "start" ? entry.name : null,
  };
}

export function mergeServerActiveOperation(
  existing: ModelOpEntry | undefined,
  serverOp: ServerActiveOp,
  config: string,
  name: string,
  nowMs: number,
): ModelOpEntry | null {
  if (serverOp.kind !== "model_start" && serverOp.kind !== "model_stop") return null;
  if (serverOp.state !== "queued" && serverOp.state !== "running") return null;
  if (existing && existing.operationId === serverOp.operation_id) {
    if (!isActiveOpPhase(existing.phase)) return existing;
    return transitionOnPoll(existing, serverOp.state);
  }
  const kind: ModelOpKind = serverOp.kind === "model_start" ? "start" : "stop";
  const startedSec = serverOp.started_at ?? serverOp.created_at;
  const startedAt = typeof startedSec === "number" && startedSec > 0 ? startedSec * 1000 : nowMs;
  return {
    config,
    name,
    kind,
    phase: kind === "start" ? (serverOp.state === "running" ? "loading" : "queued") : "stopping",
    operationId: serverOp.operation_id,
    startedAt,
    finishedAt: null,
    errorMessage: null,
    errorCode: null,
    logModel: null,
    reassignedFromPort: null,
    port: null,
    summaryText: null,
  };
}

export function isStartTransitionActive(
  entry: ModelOpEntry | null | undefined,
  backendState: string,
  backendActiveOp: ServerActiveOp | null | undefined,
): boolean {
  if (entry && entry.kind === "start" && isActiveOpPhase(entry.phase)) return true;
  if (backendActiveOp && backendActiveOp.kind === "model_start") return true;
  return backendState === "loading";
}

export function isStopTransitionActive(
  entry: ModelOpEntry | null | undefined,
  backendActiveOp: ServerActiveOp | null | undefined,
): boolean {
  if (entry && entry.kind === "stop" && isActiveOpPhase(entry.phase)) return true;
  return Boolean(backendActiveOp && backendActiveOp.kind === "model_stop");
}

export function isAnyModelBusy(
  entry: ModelOpEntry | null | undefined,
  backendState: string,
  backendActiveOp: ServerActiveOp | null | undefined,
): boolean {
  if (entry && isActiveOpPhase(entry.phase)) return true;
  if (backendActiveOp && (backendActiveOp.kind === "model_start" || backendActiveOp.kind === "model_stop")) {
    return true;
  }
  return backendState === "loading";
}

export function resolveEffectiveModelState(
  backendState: EffectiveModelState | string,
  backendActiveOp: ServerActiveOp | null | undefined,
  entry: ModelOpEntry | null | undefined,
): EffectiveModelState {
  if (entry && isActiveOpPhase(entry.phase)) {
    if (entry.kind === "start") {
      return entry.phase === "loading" ? "loading" : "starting";
    }
    if (entry.kind === "stop") {
      return "stopping";
    }
  }
  if (backendActiveOp) {
    if (backendActiveOp.kind === "model_start") return "loading";
    if (backendActiveOp.kind === "model_stop") return "stopping";
  }
  if (
    backendState === "checking" ||
    backendState === "downloading" ||
    backendState === "loading" ||
    backendState === "referenced" ||
    backendState === "running" ||
    backendState === "stopped"
  ) {
    return backendState;
  }
  return "unknown";
}

export function isStartFailedState(
  entry: ModelOpEntry | null | undefined,
  backendState: string,
  backendActiveOp: ServerActiveOp | null | undefined,
): boolean {
  if (!entry || entry.kind !== "start" || entry.phase !== "failed") return false;
  if (backendActiveOp) return false;
  return backendState !== "running" && backendState !== "loading";
}

export function formatElapsedSeconds(startedAtMs: number, nowMs: number): number {
  if (!Number.isFinite(startedAtMs) || !Number.isFinite(nowMs)) return 0;
  return Math.max(0, Math.floor((nowMs - startedAtMs) / 1000));
}
