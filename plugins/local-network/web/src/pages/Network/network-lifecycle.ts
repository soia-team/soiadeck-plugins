export type NetworkOpKind = "refresh" | "probe" | "apps_refresh" | "history_load" | "apps_history_load";

export type NetworkOpPhase = "idle" | "running" | "succeeded" | "failed" | "timed_out" | "cancelled";

export interface NetworkOpState {
  readonly kind: NetworkOpKind;
  readonly phase: NetworkOpPhase;
  readonly startedAt: number | null;
  readonly finishedAt: number | null;
  readonly errorCode: string | null;
  readonly errorMessage: string | null;
}

export type NetworkBannerState =
  | "offline"
  | "no_perm"
  | "probing"
  | "scanning"
  | "error"
  | "no_devices"
  | "ready"
  | "idle";

export function createIdleNetworkOp(kind: NetworkOpKind): NetworkOpState {
  return {
    kind,
    phase: "idle",
    startedAt: null,
    finishedAt: null,
    errorCode: null,
    errorMessage: null,
  };
}

export function createNetworkOp(kind: NetworkOpKind, nowMs: number): NetworkOpState {
  return {
    kind,
    phase: "running",
    startedAt: nowMs,
    finishedAt: null,
    errorCode: null,
    errorMessage: null,
  };
}

export function completeNetworkOp(state: NetworkOpState, nowMs: number): NetworkOpState {
  return {
    ...state,
    phase: "succeeded",
    finishedAt: nowMs,
    errorCode: null,
    errorMessage: null,
  };
}

export function failNetworkOp(
  state: NetworkOpState,
  nowMs: number,
  errorCode: string,
  errorMessage: string,
): NetworkOpState {
  return {
    ...state,
    phase: "failed",
    finishedAt: nowMs,
    errorCode,
    errorMessage,
  };
}

export function timeoutNetworkOp(state: NetworkOpState, nowMs: number): NetworkOpState {
  return {
    ...state,
    phase: "timed_out",
    finishedAt: nowMs,
    errorCode: "local-network.timeout",
    errorMessage: "timeout",
  };
}

export function cancelNetworkOp(state: NetworkOpState, nowMs: number): NetworkOpState {
  if (state.phase !== "running") return state;
  return {
    ...state,
    phase: "cancelled",
    finishedAt: nowMs,
  };
}

export function isNetworkOpActive(state: NetworkOpState | null | undefined): boolean {
  return state?.phase === "running";
}

export function isNetworkOpFailedOrTimedOut(state: NetworkOpState | null | undefined): boolean {
  return state?.phase === "failed" || state?.phase === "timed_out";
}

export function canTriggerProbe(opts: {
  readonly probing: boolean;
  readonly offline: boolean;
  readonly noPerm: boolean;
}): boolean {
  return !opts.probing && !opts.offline && !opts.noPerm;
}

export function canTriggerRefresh(opts: {
  readonly refreshing: boolean;
  readonly probing: boolean;
  readonly offline: boolean;
  readonly noPerm: boolean;
}): boolean {
  return !opts.refreshing && !opts.probing && !opts.offline && !opts.noPerm;
}

export function resolveNetworkBannerState(opts: {
  readonly offline: boolean;
  readonly noPerm: boolean;
  readonly probing: boolean;
  readonly refreshing: boolean;
  readonly hasError: boolean;
  readonly hasData: boolean;
  readonly hasInterface: boolean;
  readonly seriesCount: number;
}): NetworkBannerState {
  if (opts.offline) return "offline";
  if (opts.noPerm) return "no_perm";
  if (opts.probing) return "probing";
  if (opts.refreshing) return "scanning";
  if (opts.hasError) return "error";
  if (opts.hasData && !opts.hasInterface && opts.seriesCount === 0) return "no_devices";
  if (opts.hasData && (opts.hasInterface || opts.seriesCount > 0)) return "ready";
  return "idle";
}

export function formatNetworkElapsedSeconds(startedAtMs: number | null, nowMs: number): number {
  if (startedAtMs === null || !Number.isFinite(startedAtMs) || !Number.isFinite(nowMs)) return 0;
  return Math.max(0, Math.floor((nowMs - startedAtMs) / 1000));
}

export function extractNetworkErrorCode(error: unknown): string {
  if (!error) return "request.failed";
  if (typeof error === "string") return error.trim() || "request.failed";
  if (typeof error === "object") {
    const rec = error as { code?: unknown; status?: unknown; message?: unknown };
    if (typeof rec.code === "string" && rec.code.trim()) return rec.code.trim();
    if (typeof rec.status === "number") return `http.${rec.status}`;
    if (typeof rec.message === "string" && rec.message.trim()) return rec.message.trim();
  }
  return "request.failed";
}
