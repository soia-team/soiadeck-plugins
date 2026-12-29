export type SimOpKind =
  | "select"
  | "boot"
  | "shutdown"
  | "restart"
  | "refresh"
  | "reconnect"
  | "screenshot"
  | "record_start"
  | "record_stop"
  | "takeover"
  | "handback"
  | "cancel_wait"
  | "hardware";

export type SimOpPhase = "pending" | "polling" | "succeeded" | "failed";

export interface SimOpEntry {
  readonly kind: SimOpKind;
  readonly phase: SimOpPhase;
  readonly deviceUdid: string | null;
  readonly deviceName: string | null;
  readonly startedAt: number;
  readonly finishedAt: number | null;
  readonly errorCode: string | null;
  readonly errorMessage: string | null;
}

export type SimDisplayStatus =
  | "loading"
  | "booting"
  | "shutting_down"
  | "restarting"
  | "refreshing"
  | "reconnecting"
  | "capturing"
  | "recording_starting"
  | "recording_stopping"
  | "recording"
  | "running"
  | "off"
  | "lost"
  | "busy"
  | "noxcode"
  | "nosim"
  | "fail";

export interface SimErrorView {
  readonly code: string;
  readonly messageKey: string;
  readonly retryable: boolean;
}

export function isActiveSimOp(entry: SimOpEntry | null | undefined): boolean {
  return entry?.phase === "pending" || entry?.phase === "polling";
}

export function createSimOpEntry(
  kind: SimOpKind,
  nowMs: number,
  deviceUdid: string | null = null,
  deviceName: string | null = null,
): SimOpEntry {
  return {
    kind,
    phase: "pending",
    deviceUdid,
    deviceName,
    startedAt: nowMs,
    finishedAt: null,
    errorCode: null,
    errorMessage: null,
  };
}

export function transitionSimOpOnPoll(entry: SimOpEntry): SimOpEntry {
  if (!isActiveSimOp(entry)) return entry;
  return { ...entry, phase: "polling" };
}

export function transitionSimOpOnSuccess(entry: SimOpEntry, nowMs: number): SimOpEntry {
  return {
    ...entry,
    phase: "succeeded",
    finishedAt: nowMs,
    errorCode: null,
    errorMessage: null,
  };
}

export function transitionSimOpOnFailure(
  entry: SimOpEntry,
  nowMs: number,
  errorCode: string,
  errorMessage: string,
): SimOpEntry {
  return {
    ...entry,
    phase: "failed",
    finishedAt: nowMs,
    errorCode,
    errorMessage,
  };
}

export function isSimActionBusy(entry: SimOpEntry | null | undefined, kind?: SimOpKind): boolean {
  if (!entry || !isActiveSimOp(entry)) return false;
  return kind === undefined ? true : entry.kind === kind;
}

export function isSimDevicePowerBusy(entry: SimOpEntry | null | undefined): boolean {
  if (!entry || !isActiveSimOp(entry)) return false;
  return (
    entry.kind === "select" ||
    entry.kind === "boot" ||
    entry.kind === "shutdown" ||
    entry.kind === "restart" ||
    entry.kind === "refresh"
  );
}

export function isSimCaptureBusy(entry: SimOpEntry | null | undefined): boolean {
  if (!entry || !isActiveSimOp(entry)) return false;
  return (
    entry.kind === "screenshot" ||
    entry.kind === "record_start" ||
    entry.kind === "record_stop"
  );
}

export function hasDeviceReachedTargetState(
  kind: SimOpKind,
  state: { readonly pane_state: string; readonly device_udid?: string | null; readonly stream_connected?: boolean },
  targetUdid?: string | null,
): boolean {
  if (targetUdid && state.device_udid && state.device_udid !== targetUdid) {
    return false;
  }
  if (kind === "boot" || kind === "restart") {
    return state.pane_state === "ok";
  }
  if (kind === "shutdown") {
    return state.pane_state === "off";
  }
  if (kind === "reconnect") {
    return state.pane_state === "ok" && Boolean(state.stream_connected);
  }
  return state.pane_state !== "loading" && state.pane_state !== "boot";
}

export function resolveSimDisplayStatus(
  paneState: string,
  recording: boolean,
  initialLoading: boolean,
  activeOp: SimOpEntry | null | undefined,
): SimDisplayStatus {
  if (activeOp && isActiveSimOp(activeOp)) {
    if (activeOp.kind === "boot") return "booting";
    if (activeOp.kind === "shutdown") return "shutting_down";
    if (activeOp.kind === "restart") return "restarting";
    if (activeOp.kind === "refresh") return "refreshing";
    if (activeOp.kind === "reconnect") return "reconnecting";
    if (activeOp.kind === "screenshot") return "capturing";
    if (activeOp.kind === "record_start") return "recording_starting";
    if (activeOp.kind === "record_stop") return "recording_stopping";
    if (activeOp.kind === "select") return "loading";
  }
  if (initialLoading || paneState === "loading") return "loading";
  if (paneState === "boot") return "booting";
  if (paneState === "noxcode") return "noxcode";
  if (paneState === "nosim") return "nosim";
  if (paneState === "fail") return "fail";
  if (paneState === "busy") return "busy";
  if (paneState === "lost") return "lost";
  if (paneState === "off") return "off";
  if (recording) return "recording";
  return "running";
}

export function resolveSimErrorView(errorCode: string | null | undefined, paneState?: string): SimErrorView {
  const code = (errorCode ?? "").trim();
  if (code === "ios_simulator.xcode_unavailable" || paneState === "noxcode") {
    return {
      code: code || "ios_simulator.xcode_unavailable",
      messageKey: "ios-simulator.error.xcode_unavailable",
      retryable: true,
    };
  }
  if (code === "ios_simulator.platform_unsupported") {
    return {
      code,
      messageKey: "ios-simulator.error.platform_unsupported",
      retryable: false,
    };
  }
  if (code === "ios_simulator.no_devices" || paneState === "nosim") {
    return {
      code: code || "ios_simulator.no_devices",
      messageKey: "ios-simulator.error.no_devices",
      retryable: true,
    };
  }
  if (code === "ios_simulator.device_busy" || paneState === "busy") {
    return {
      code: code || "ios_simulator.device_busy",
      messageKey: "ios-simulator.error.device_busy",
      retryable: true,
    };
  }
  if (code === "ios_simulator.takeover_required") {
    return {
      code,
      messageKey: "ios-simulator.error.takeover_required",
      retryable: false,
    };
  }
  if (code === "ios_simulator.timeout") {
    return {
      code,
      messageKey: "ios-simulator.error.timeout",
      retryable: true,
    };
  }
  if (code === "ios_simulator.stream_disconnected" || paneState === "lost") {
    return {
      code: code || "ios_simulator.stream_disconnected",
      messageKey: "ios-simulator.error.stream_disconnected",
      retryable: true,
    };
  }
  if (code === "ios_simulator.boot_failed") {
    return {
      code,
      messageKey: "ios-simulator.error.boot_failed",
      retryable: true,
    };
  }
  if (code === "ios_simulator.shutdown_failed") {
    return {
      code,
      messageKey: "ios-simulator.error.shutdown_failed",
      retryable: true,
    };
  }
  if (code === "ios_simulator.restart_failed") {
    return {
      code,
      messageKey: "ios-simulator.error.restart_failed",
      retryable: true,
    };
  }
  if (code === "ios_simulator.simctl_failed" || paneState === "fail") {
    return {
      code: code || "ios_simulator.simctl_failed",
      messageKey: "ios-simulator.error.simctl_failed",
      retryable: true,
    };
  }
  if (
    code === "ios_simulator.recording_active" ||
    code === "ios_simulator.recording_not_active" ||
    code === "ios_simulator.capture_failed"
  ) {
    return {
      code,
      messageKey: "ios-simulator.error.capture_failed",
      retryable: true,
    };
  }
  return {
    code: code || "ios_simulator.action_failed",
    messageKey: "ios-simulator.error.action_failed",
    retryable: true,
  };
}

export function formatElapsedSeconds(startedAtMs: number, nowMs: number): number {
  if (!Number.isFinite(startedAtMs) || !Number.isFinite(nowMs)) return 0;
  return Math.max(0, Math.floor((nowMs - startedAtMs) / 1000));
}
