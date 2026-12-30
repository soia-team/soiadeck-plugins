import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchDevices,
  fetchRuntimeStatus,
  fetchSessionState,
  IosSimApiError,
  postCapture,
  postControl,
  postDeviceAction,
  postHardwareAction,
  postInput,
} from "../../api/client";
import { consumeSimulatorStream } from "../../api/stream";
import { renderAnnotatedImage } from "./SimAnnotationOverlay";
import {
  createSimOpEntry,
  formatElapsedSeconds,
  hasDeviceReachedTargetState,
  isActiveSimOp,
  isSimActionBusy,
  isSimCaptureBusy,
  isSimDevicePowerBusy,
  transitionSimOpOnFailure,
  transitionSimOpOnPoll,
  transitionSimOpOnSuccess,
  type SimOpEntry,
  type SimOpKind,
} from "./sim-lifecycle";
import type {
  AnnotationShape,
  ComposerAttachmentPayload,
  FramePayload,
  InputRequestPayload,
  InteractionMode,
  PaneState,
  RuntimeState,
  SessionSimState,
  SimulatorDevice,
  ToastNotice,
  ZoomLevel,
} from "./types";

const MAX_RECONNECT_DELAY_MS = 8000;
const BASE_RECONNECT_DELAY_MS = 1000;
const TOAST_DURATION_MS = 2600;
const SIM_OP_POLL_INTERVAL_MS = 1000;
const SIM_OP_TIMEOUT_MS = 45_000;

export interface SimActionErrorNotice {
  readonly code: string;
  readonly message: string;
  readonly retryKind: SimOpKind;
}

function defaultSessionState(sessionId: string): SessionSimState {
  return {
    session_id: sessionId,
    pane_state: "loading",
    device_udid: null,
    device_name: null,
    os_version: null,
    device_family: "iphone",
    screen_width: 393,
    screen_height: 852,
    orientation: "portrait",
    appearance: "light",
    recording: false,
    recording_started_at: null,
    control_state: "idle",
    control_reason: null,
    agent_action: null,
    busy_owner: null,
    stream_connected: false,
    error_code: null,
    updated_at: 0,
  };
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function unwrapSessionState(value: unknown): SessionSimState | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const record = value as Record<string, unknown>;
  if (typeof record.pane_state === "string") {
    return value as SessionSimState;
  }
  const nested = record.state;
  if (
    nested &&
    typeof nested === "object" &&
    !Array.isArray(nested) &&
    typeof (nested as Record<string, unknown>).pane_state === "string"
  ) {
    return nested as SessionSimState;
  }
  return null;
}

function pickPreferredDevice(
  devices: readonly SimulatorDevice[],
  sessionId: string,
): SimulatorDevice {
  const isFree = (device: SimulatorDevice) =>
    device.owner_session_id === null || device.owner_session_id === sessionId;
  return (
    devices.find((device) => isFree(device) && device.state === "Booted") ??
    devices.find(isFree) ??
    devices[0]!
  );
}

export type PanelBridgeMessage =
  | {
      readonly t: "composer.attach";
      readonly id: number;
      readonly sessionId: string;
      readonly fileName: string;
      readonly mimeType: string;
      readonly dataBase64: string;
      readonly text?: string;
    }
  | { readonly t: "open-session"; readonly sessionId: string };

export type PanelBridgeHostReply =
  | {
      readonly t: "result";
      readonly id: number;
      readonly value?: { readonly ok?: boolean };
    }
  | {
      readonly t: "error";
      readonly id: number;
      readonly error?: {
        readonly code?: string;
        readonly message?: string;
        readonly status?: number;
      };
    };

export type PanelBridgeSenderResult = PanelBridgeHostReply | { readonly ok: boolean } | boolean | void;

export type PanelBridgeDeliveryResult =
  | { readonly ok: true }
  | {
      readonly ok: false;
      readonly reason: "no_host_bridge" | "invalid_payload" | "unconfirmed" | "rejected" | "send_failed" | "timeout";
    };

export type PanelBridgeSender = (
  message: PanelBridgeMessage,
) => PanelBridgeSenderResult | Promise<PanelBridgeSenderResult>;
export type ComposerAttachCallback = (
  attachment: ComposerAttachmentPayload,
) => boolean | void | Promise<boolean | void>;

const DEFAULT_ATTACH_ACK_TIMEOUT_MS = 3000;

const ALLOWED_PANEL_ATTACH_MIME_TYPES = new Set([
  "image/png",
  "image/jpeg",
  "image/webp",
  "video/mp4",
  "video/webm",
  "video/quicktime",
]);
const SAFE_PANEL_SESSION_ID_RE = /^[A-Za-z0-9._-]{1,128}$/;
const SAFE_PANEL_FILE_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._ -]{0,127}$/;
const PANEL_BASE64_BODY_RE = /^[A-Za-z0-9+/]+={0,2}$/;
const MAX_PANEL_ATTACH_BASE64_CHARS = 950_000;
const MAX_PANEL_ATTACH_TEXT_CHARS = 4_000;

let activePanelBridgeSender: PanelBridgeSender | null = null;
let nextComposerAttachId = 1;

function allocateComposerAttachId(explicitId?: number): number {
  if (typeof explicitId === "number" && Number.isSafeInteger(explicitId) && explicitId > 0) {
    return explicitId;
  }
  const id = nextComposerAttachId;
  nextComposerAttachId = id >= Number.MAX_SAFE_INTEGER ? 1 : id + 1;
  return id;
}

/** Register the host-managed private MessageChannel sender for PluginFrame panel events. */
export function setPanelBridgeSender(sender: PanelBridgeSender | null): void {
  activePanelBridgeSender = sender;
}

function parseSafePanelSessionId(raw: string): string | null {
  if (!SAFE_PANEL_SESSION_ID_RE.test(raw) || raw.includes("..")) return null;
  return raw;
}

function stripDisallowedControlChars(value: string): string {
  let out = "";
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if ((code < 0x20 && code !== 0x09 && code !== 0x0a && code !== 0x0d) || code === 0x7f) {
      continue;
    }
    out += value[i];
  }
  return out;
}

function toBase64Body(dataUrl: string | undefined, expectedMimeType: string): string | null {
  if (!dataUrl) return null;
  const commaIdx = dataUrl.indexOf(",");
  if (commaIdx <= 0) return null;
  const header = dataUrl.slice(0, commaIdx).trim().toLowerCase();
  if (header !== `data:${expectedMimeType.toLowerCase()};base64`) return null;
  const body = dataUrl.slice(commaIdx + 1).replace(/\s+/g, "");
  if (
    !body ||
    body.length > MAX_PANEL_ATTACH_BASE64_CHARS ||
    body.length % 4 !== 0 ||
    !PANEL_BASE64_BODY_RE.test(body)
  ) {
    return null;
  }
  return body;
}

function buildComposerAttachFileName(payload: ComposerAttachmentPayload): string {
  const ext =
    payload.mimeType === "image/jpeg"
      ? "jpg"
      : payload.mimeType === "image/webp"
        ? "webp"
        : payload.mimeType === "video/mp4"
          ? "mp4"
          : payload.mimeType === "video/webm"
            ? "webm"
            : payload.mimeType === "video/quicktime"
              ? "mov"
              : "png";
  const candidate = `ios-sim-${payload.kind}.${ext}`;
  return SAFE_PANEL_FILE_NAME_RE.test(candidate) && !candidate.includes("..")
    ? candidate
    : "ios-sim-capture.png";
}

/** Build a validated PluginFrame `composer.attach` request with numeric ID matching host frame constraints. */
export function createPanelComposerAttachMessage(
  payload: ComposerAttachmentPayload,
  id?: number,
): Extract<PanelBridgeMessage, { t: "composer.attach" }> | null {
  const sessionId = parseSafePanelSessionId(payload.sessionId);
  const mimeType = String(payload.mimeType ?? "").trim().toLowerCase();
  if (!sessionId || !ALLOWED_PANEL_ATTACH_MIME_TYPES.has(mimeType)) return null;
  const dataBase64 = toBase64Body(payload.dataUrl, mimeType);
  if (!dataBase64) return null;
  const fileName = buildComposerAttachFileName({ ...payload, mimeType });
  const sanitizedText = payload.note
    ? stripDisallowedControlChars(payload.note).slice(0, MAX_PANEL_ATTACH_TEXT_CHARS)
    : undefined;
  return {
    t: "composer.attach",
    id: allocateComposerAttachId(id),
    sessionId,
    fileName,
    mimeType,
    dataBase64,
    ...(sanitizedText ? { text: sanitizedText } : {}),
  };
}

function interpretAttachReply(
  value: PanelBridgeSenderResult,
  expectedId?: number,
): PanelBridgeDeliveryResult {
  if (value === true) return { ok: true };
  if (value === false) return { ok: false, reason: "rejected" };
  if (!value || typeof value !== "object") return { ok: false, reason: "unconfirmed" };
  const record = value as Record<string, unknown>;
  if (record.t === "result") {
    if (typeof expectedId === "number" && record.id !== expectedId) {
      return { ok: false, reason: "unconfirmed" };
    }
    const inner = record.value;
    if (inner && typeof inner === "object" && (inner as Record<string, unknown>).ok === true) {
      return { ok: true };
    }
    return { ok: false, reason: "rejected" };
  }
  if (record.t === "error") {
    if (typeof expectedId === "number" && record.id !== expectedId) {
      return { ok: false, reason: "unconfirmed" };
    }
    return { ok: false, reason: "rejected" };
  }
  if (typeof record.ok === "boolean") {
    return record.ok ? { ok: true } : { ok: false, reason: "rejected" };
  }
  return { ok: false, reason: "unconfirmed" };
}

/** Create a PanelBridgeSender over a PluginFrame MessagePort matching numeric composer.attach reply IDs. */
export function createMessagePortPanelBridgeSender(
  port: Pick<MessagePort, "postMessage" | "addEventListener" | "removeEventListener">,
  timeoutMs = DEFAULT_ATTACH_ACK_TIMEOUT_MS,
): PanelBridgeSender {
  return (message: PanelBridgeMessage) => {
    if (message.t !== "composer.attach") {
      port.postMessage(JSON.stringify(message));
      return undefined;
    }
    const expectedId = message.id;
    return new Promise<PanelBridgeSenderResult>((resolve, reject) => {
      let settled = false;
      const cleanup = () => {
        port.removeEventListener("message", onMessage);
        clearTimeout(timer);
      };
      const onMessage = (event: MessageEvent) => {
        if (settled) return;
        let parsed: unknown;
        try {
          parsed = typeof event.data === "string" ? JSON.parse(event.data) : event.data;
        } catch {
          return;
        }
        if (!parsed || typeof parsed !== "object") return;
        const rec = parsed as Record<string, unknown>;
        if ((rec.t !== "result" && rec.t !== "error") || rec.id !== expectedId) return;
        settled = true;
        cleanup();
        resolve(parsed as PanelBridgeHostReply);
      };
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        cleanup();
        resolve(undefined);
      }, Math.max(50, timeoutMs));
      port.addEventListener("message", onMessage);
      try {
        port.postMessage(JSON.stringify(message));
      } catch (err) {
        if (!settled) {
          settled = true;
          cleanup();
          reject(err);
        }
      }
    });
  };
}

async function awaitAttachConfirmation(
  invoke: () => PanelBridgeSenderResult | Promise<PanelBridgeSenderResult>,
  timeoutMs: number,
  expectedId?: number,
): Promise<PanelBridgeDeliveryResult> {
  let timer: ReturnType<typeof setTimeout> | null = null;
  try {
    const outcome = await Promise.race<
      { readonly kind: "settled"; readonly value: PanelBridgeSenderResult } | { readonly kind: "timeout" }
    >([
      Promise.resolve()
        .then(() => invoke())
        .then((value) => ({ kind: "settled" as const, value })),
      new Promise<{ readonly kind: "timeout" }>((resolve) => {
        timer = setTimeout(() => resolve({ kind: "timeout" }), Math.max(50, timeoutMs));
      }),
    ]);
    if (outcome.kind === "timeout") return { ok: false, reason: "timeout" };
    return interpretAttachReply(outcome.value, expectedId);
  } catch {
    return { ok: false, reason: "send_failed" };
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

/**
 * Deliver a composer attachment and report success only on explicit host confirmation.
 * Returns a failure reason when no bridge is registered, validation fails, or the host does not confirm.
 */
export async function deliverComposerAttachment(
  payload: ComposerAttachmentPayload,
  callback?: ComposerAttachCallback,
  options?: { readonly timeoutMs?: number },
): Promise<PanelBridgeDeliveryResult> {
  const sender = activePanelBridgeSender;
  if (!callback && !sender) {
    return { ok: false, reason: "no_host_bridge" };
  }
  const message = createPanelComposerAttachMessage(payload);
  if (!message) return { ok: false, reason: "invalid_payload" };
  const timeoutMs = options?.timeoutMs ?? DEFAULT_ATTACH_ACK_TIMEOUT_MS;
  if (sender) {
    if (callback) {
      const cbResult = await awaitAttachConfirmation(() => callback(payload), timeoutMs);
      if (
        !cbResult.ok &&
        (cbResult.reason === "rejected" || cbResult.reason === "send_failed" || cbResult.reason === "timeout")
      ) {
        return cbResult;
      }
    }
    return awaitAttachConfirmation(() => sender(message), timeoutMs, message.id);
  }
  return awaitAttachConfirmation(() => callback!(payload), timeoutMs);
}

function emitOpenSession(sessionId: string, callback?: (targetSessionId: string) => void): void {
  callback?.(sessionId);
  if (!activePanelBridgeSender) return;
  const safeSessionId = parseSafePanelSessionId(sessionId);
  if (safeSessionId) {
    activePanelBridgeSender({ t: "open-session", sessionId: safeSessionId });
  }
}

export interface UseIosSimOptions {
  readonly sessionId: string;
  readonly sessionTitle?: string;
  readonly onAttachToComposer?: ComposerAttachCallback;
  readonly onOpenSession?: (sessionId: string) => void;
  readonly toastMessages: {
    readonly recheck: string;
    readonly reconnect: string;
    readonly booting: string;
    readonly shuttingDown: string;
    readonly restarting: string;
    readonly restartDone: string;
    readonly home: string;
    readonly screenshot: string;
    readonly recordStart: string;
    readonly recordStop: string;
    readonly markSent: string;
    readonly attachFailed: string;
    readonly lock: string;
    readonly appearanceDark: string;
    readonly appearanceLight: string;
    readonly shutdown: string;
    readonly takeover: string;
    readonly handback: string;
    readonly cancelWait: string;
    readonly actionFailed: string;
    readonly bootFailed: string;
    readonly shutdownFailed: string;
    readonly restartFailed: string;
    readonly captureFailed: string;
    readonly opTimeout: string;
  };
}

export function useIosSim({
  sessionId,
  sessionTitle,
  onAttachToComposer,
  onOpenSession,
  toastMessages,
}: UseIosSimOptions) {
  const [runtimeState, setRuntimeState] = useState<RuntimeState | null>(null);
  const [devices, setDevices] = useState<readonly SimulatorDevice[]>([]);
  const [sessionState, setSessionState] = useState<SessionSimState>(() => defaultSessionState(sessionId));
  const [initialLoading, setInitialLoading] = useState(true);
  const [frame, setFrame] = useState<FramePayload | null>(null);
  const [zoom, setZoom] = useState<ZoomLevel>("fit");
  const [mode, setMode] = useState<InteractionMode>("point");
  const [menuOpen, setMenuOpen] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [hintVisible, setHintVisible] = useState(false);
  const [annotations, setAnnotations] = useState<readonly AnnotationShape[]>([]);
  const [annotationNote, setAnnotationNote] = useState("");
  const [sendingAnnotation, setSendingAnnotation] = useState(false);
  const [toast, setToast] = useState<ToastNotice | null>(null);
  const [streamGeneration, setStreamGeneration] = useState(0);
  const [activeOp, setActiveOp] = useState<SimOpEntry | null>(null);
  const [lastError, setLastError] = useState<SimActionErrorNotice | null>(null);
  const [clockNow, setClockNow] = useState(() => Date.now());

  const toastTimerRef = useRef<number | null>(null);
  const toastSeqRef = useRef(0);
  const loadSeqRef = useRef(0);
  const pollSeqRef = useRef(0);
  const pollAbortRef = useRef<AbortController | null>(null);
  const frameEpochRef = useRef(0);
  const mountedRef = useRef(true);
  const activeOpRef = useRef<SimOpEntry | null>(null);
  activeOpRef.current = activeOp;
  const sessionIdRef = useRef(sessionId);
  sessionIdRef.current = sessionId;
  const sessionStateRef = useRef(sessionState);
  sessionStateRef.current = sessionState;
  const frameRef = useRef(frame);
  frameRef.current = frame;
  const sessionTitleRef = useRef(sessionTitle);
  sessionTitleRef.current = sessionTitle;
  const actionFailedRef = useRef(toastMessages.actionFailed);
  actionFailedRef.current = toastMessages.actionFailed;

  const cancelActivePoll = useCallback(() => {
    pollSeqRef.current += 1;
    if (pollAbortRef.current) {
      pollAbortRef.current.abort();
      pollAbortRef.current = null;
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      cancelActivePoll();
      if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    };
  }, [cancelActivePoll]);

  const opActive = isActiveSimOp(activeOp);
  useEffect(() => {
    if (!opActive) return undefined;
    setClockNow(Date.now());
    const id = window.setInterval(() => {
      if (mountedRef.current) setClockNow(Date.now());
    }, 1000);
    return () => window.clearInterval(id);
  }, [opActive]);

  const beginOp = useCallback(
    (kind: SimOpKind, deviceUdid?: string | null, deviceName?: string | null): SimOpEntry => {
      const entry = createSimOpEntry(
        kind,
        Date.now(),
        deviceUdid ?? sessionStateRef.current.device_udid,
        deviceName ?? sessionStateRef.current.device_name,
      );
      activeOpRef.current = entry;
      setActiveOp(entry);
      setClockNow(entry.startedAt);
      setLastError(null);
      return entry;
    },
    [],
  );

  const finishOpSuccess = useCallback((entry: SimOpEntry) => {
    if (!mountedRef.current) return;
    if (activeOpRef.current?.startedAt !== entry.startedAt || activeOpRef.current?.kind !== entry.kind) {
      return;
    }
    const done = transitionSimOpOnSuccess(entry, Date.now());
    activeOpRef.current = done;
    setActiveOp(done);
    setLastError(null);
  }, []);

  const finishOpFailure = useCallback((entry: SimOpEntry, code: string, message: string) => {
    if (!mountedRef.current) return;
    if (activeOpRef.current?.startedAt !== entry.startedAt || activeOpRef.current?.kind !== entry.kind) {
      return;
    }
    const failed = transitionSimOpOnFailure(entry, Date.now(), code, message);
    activeOpRef.current = failed;
    setActiveOp(failed);
    setLastError({ code, message, retryKind: entry.kind });
  }, []);

  const clearLastError = useCallback(() => {
    setLastError(null);
    setActiveOp((prev) => (prev && !isActiveSimOp(prev) ? null : prev));
  }, []);

  const pollUntilTargetState = useCallback(
    async (
      entry: SimOpEntry,
      targetKind: SimOpKind,
      targetUdid: string | null | undefined,
      timeoutMs = SIM_OP_TIMEOUT_MS,
    ): Promise<{ ok: true; state: SessionSimState } | { ok: false; code: string; cancelled?: boolean }> => {
      cancelActivePoll();
      const seq = pollSeqRef.current;
      const controller = new AbortController();
      pollAbortRef.current = controller;
      const deadline = Date.now() + timeoutMs;

      if (mountedRef.current && activeOpRef.current?.startedAt === entry.startedAt) {
        const polling = transitionSimOpOnPoll(entry);
        activeOpRef.current = polling;
        setActiveOp(polling);
      }

      try {
        while (mountedRef.current && seq === pollSeqRef.current && !controller.signal.aborted) {
          if (hasDeviceReachedTargetState(targetKind, sessionStateRef.current, targetUdid)) {
            return { ok: true, state: sessionStateRef.current };
          }
          if (Date.now() >= deadline) {
            return { ok: false, code: "ios_simulator.timeout" };
          }
          await new Promise<void>((resolve) => {
            const timer = window.setTimeout(resolve, SIM_OP_POLL_INTERVAL_MS);
            controller.signal.addEventListener(
              "abort",
              () => {
                window.clearTimeout(timer);
                resolve();
              },
              { once: true },
            );
          });
          if (!mountedRef.current || seq !== pollSeqRef.current || controller.signal.aborted) {
            return { ok: false, code: "cancelled", cancelled: true };
          }
          try {
            const latest = await fetchSessionState(sessionIdRef.current, controller.signal);
            if (!mountedRef.current || seq !== pollSeqRef.current || controller.signal.aborted) {
              return { ok: false, code: "cancelled", cancelled: true };
            }
            setSessionState(latest);
            if (hasDeviceReachedTargetState(targetKind, latest, targetUdid)) {
              return { ok: true, state: latest };
            }
            if (latest.pane_state === "fail" || latest.pane_state === "busy") {
              return { ok: false, code: latest.error_code ?? `ios_simulator.${latest.pane_state}` };
            }
          } catch (pollErr) {
            if (isAbortError(pollErr) || controller.signal.aborted) {
              return { ok: false, code: "cancelled", cancelled: true };
            }
          }
        }
        return { ok: false, code: "cancelled", cancelled: true };
      } finally {
        if (pollAbortRef.current === controller) {
          pollAbortRef.current = null;
        }
      }
    },
    [cancelActivePoll],
  );

  const showToast = useCallback((text: string, tone: "info" | "warn" = "info") => {
    if (!mountedRef.current) return;
    if (toastTimerRef.current !== null) window.clearTimeout(toastTimerRef.current);
    toastSeqRef.current += 1;
    setToast({ id: toastSeqRef.current, text, tone });
    toastTimerRef.current = window.setTimeout(() => {
      if (mountedRef.current) setToast(null);
    }, TOAST_DURATION_MS);
  }, []);

  const applyServerState = useCallback((next: SessionSimState) => {
    if (!mountedRef.current) return;
    setSessionState(next);
    if (next.control_state === "human_takeover" || next.control_state === "idle") {
      setHintVisible(false);
    }
  }, []);

  const handleActionError = useCallback(
    (error: unknown, fallbackMessage: string) => {
      if (isAbortError(error)) return;
      if (error instanceof IosSimApiError) {
        if (error.code === "ios_simulator.takeover_required") {
          setHintVisible(true);
          return;
        }
        if (error.code === "ios_simulator.device_busy") {
          const details = error.details;
          const ownerId =
            typeof details?.owner_session_id === "string" ? details.owner_session_id : "";
          const ownerTitle =
            typeof details?.owner_session_title === "string" ? details.owner_session_title : null;
          setSessionState((prev) => ({
            ...prev,
            pane_state: "busy",
            busy_owner: { session_id: ownerId, session_title: ownerTitle },
            error_code: error.code,
          }));
          return;
        }
      }
      showToast(fallbackMessage, "warn");
    },
    [showToast],
  );

  const loadSnapshot = useCallback(
    async (refresh = false, signal?: AbortSignal) => {
      const seq = ++loadSeqRef.current;
      setInitialLoading(true);
      setSessionState((prev) => ({ ...prev, pane_state: "loading", error_code: null }));
      try {
        const runtime = await fetchRuntimeStatus(signal);
        if (!mountedRef.current || seq !== loadSeqRef.current) return;
        setRuntimeState(runtime.state);
        if (runtime.state !== "ok") {
          setDevices([]);
          setSessionState((prev) => ({
            ...prev,
            session_id: sessionId,
            pane_state: runtime.state,
            error_code: runtime.error_code,
          }));
          return;
        }
        const [deviceResult, stateResult] = await Promise.all([
          fetchDevices(refresh, signal),
          fetchSessionState(sessionId, signal),
        ]);
        if (!mountedRef.current || seq !== loadSeqRef.current) return;
        if (deviceResult.status !== "ok") {
          setRuntimeState(deviceResult.status);
          setDevices(deviceResult.devices);
          setSessionState((prev) => ({
            ...prev,
            session_id: sessionId,
            pane_state: deviceResult.status,
            error_code: deviceResult.error_code,
          }));
          return;
        }
        setDevices(deviceResult.devices);
        setSessionState(stateResult);
        if (deviceResult.devices.length > 0 && stateResult.device_udid === null) {
          const preferred = pickPreferredDevice(deviceResult.devices, sessionId);
          const currentTitle = sessionTitleRef.current;
          try {
            const selected = await postDeviceAction(
              sessionId,
              {
                action: "select",
                udid: preferred.udid,
                ...(currentTitle ? { session_title: currentTitle } : {}),
              },
              signal,
            );
            if (!mountedRef.current || seq !== loadSeqRef.current) return;
            const next = unwrapSessionState(selected);
            if (next) applyServerState(next);
          } catch (selectError) {
            if (isAbortError(selectError) || !mountedRef.current || seq !== loadSeqRef.current) return;
            handleActionError(selectError, actionFailedRef.current);
          }
        }
      } catch (error) {
        if (isAbortError(error) || !mountedRef.current || seq !== loadSeqRef.current) return;
        setRuntimeState("fail");
        setSessionState((prev) => ({
          ...prev,
          session_id: sessionId,
          pane_state: "fail",
          error_code: error instanceof IosSimApiError ? error.code : "ios_simulator.simctl_failed",
        }));
      } finally {
        if (mountedRef.current && seq === loadSeqRef.current) {
          setInitialLoading(false);
        }
      }
    },
    [sessionId, applyServerState, handleActionError],
  );

  useEffect(() => {
    const controller = new AbortController();
    cancelActivePoll();
    activeOpRef.current = null;
    setActiveOp(null);
    setLastError(null);
    frameEpochRef.current += 1;
    setFrame(null);
    setHintVisible(false);
    setAnnotations([]);
    setAnnotationNote("");
    setMode("point");
    void loadSnapshot(false, controller.signal);
    return () => {
      controller.abort();
      cancelActivePoll();
    };
  }, [sessionId, loadSnapshot, cancelActivePoll]);

  useEffect(() => {
    if (runtimeState !== "ok") return undefined;
    const controller = new AbortController();
    let reconnectTimer: number | null = null;
    let attempt = 0;

    const markDisconnected = () => {
      if (!mountedRef.current || controller.signal.aborted) return;
      setSessionState((prev) =>
        prev.pane_state === "ok"
          ? { ...prev, pane_state: "lost", stream_connected: false }
          : { ...prev, stream_connected: false },
      );
    };

    const scheduleReconnect = () => {
      if (!mountedRef.current || controller.signal.aborted || reconnectTimer !== null) return;
      const delay = Math.min(MAX_RECONNECT_DELAY_MS, BASE_RECONNECT_DELAY_MS * 2 ** Math.min(attempt, 3));
      attempt += 1;
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null;
        connect();
      }, delay);
    };

    const connect = () => {
      if (controller.signal.aborted) return;
      const connectedEpoch = frameEpochRef.current;
      void consumeSimulatorStream(sessionId, controller.signal, {
        onOpen: () => {
          attempt = 0;
        },
        onState: (next) => {
          applyServerState(next);
        },
        onFrame: (nextFrame) => {
          if (!mountedRef.current || frameEpochRef.current !== connectedEpoch) return;
          setFrame((prev) => (prev && nextFrame.seq < prev.seq ? prev : nextFrame));
        },
        onHeartbeat: () => {
          if (!mountedRef.current) return;
          setSessionState((prev) => (prev.stream_connected ? prev : { ...prev, stream_connected: true }));
        },
        onDisconnect: () => {
          markDisconnected();
        },
      })
        .then(() => {
          if (!controller.signal.aborted && mountedRef.current) {
            markDisconnected();
            scheduleReconnect();
          }
        })
        .catch(() => {
          markDisconnected();
          scheduleReconnect();
        });
    };

    connect();
    return () => {
      controller.abort();
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
    };
  }, [runtimeState, sessionId, streamGeneration, applyServerState]);

  const refreshDevicesQuietly = useCallback(async () => {
    try {
      const deviceResult = await fetchDevices(true);
      if (mountedRef.current && deviceResult.status === "ok") {
        setDevices(deviceResult.devices);
      }
    } catch {
      // Best-effort refresh after state transition converges.
    }
  }, []);

  const recheck = useCallback(async () => {
    if (isSimActionBusy(activeOpRef.current, "refresh")) return;
    cancelActivePoll();
    const op = beginOp("refresh");
    showToast(toastMessages.recheck);
    try {
      await loadSnapshot(true);
      if (!mountedRef.current) return;
      if (sessionStateRef.current.pane_state === "fail") {
        finishOpFailure(
          op,
          sessionStateRef.current.error_code ?? "ios_simulator.simctl_failed",
          toastMessages.actionFailed,
        );
      } else {
        finishOpSuccess(op);
      }
    } catch (error) {
      if (isAbortError(error)) return;
      const code = error instanceof IosSimApiError ? error.code : "ios_simulator.simctl_failed";
      finishOpFailure(op, code, toastMessages.actionFailed);
    }
  }, [cancelActivePoll, beginOp, loadSnapshot, showToast, toastMessages.recheck, toastMessages.actionFailed, finishOpSuccess, finishOpFailure]);

  const selectDevice = useCallback(
    async (udid: string) => {
      if (isSimDevicePowerBusy(activeOpRef.current)) return;
      cancelActivePoll();
      const targetDevice = devices.find((item) => item.udid === udid);
      const op = beginOp("select", udid, targetDevice?.name ?? null);
      frameEpochRef.current += 1;
      setFrame(null);
      try {
        const next = await postDeviceAction(sessionId, {
          action: "select",
          udid,
          ...(sessionTitle ? { session_title: sessionTitle } : {}),
        });
        applyServerState(next);
        frameEpochRef.current += 1;
        setFrame(null);
        setStreamGeneration((n) => n + 1);
        finishOpSuccess(op);
      } catch (error) {
        if (!isAbortError(error)) {
          const code = error instanceof IosSimApiError ? error.code : "ios_simulator.action_failed";
          finishOpFailure(op, code, toastMessages.actionFailed);
        }
        handleActionError(error, toastMessages.actionFailed);
      }
    },
    [sessionId, sessionTitle, devices, cancelActivePoll, beginOp, applyServerState, finishOpSuccess, finishOpFailure, handleActionError, toastMessages.actionFailed],
  );

  const bootDevice = useCallback(async () => {
    if (isSimDevicePowerBusy(activeOpRef.current)) return;
    cancelActivePoll();
    const udid = sessionStateRef.current.device_udid ?? undefined;
    const prevState = sessionStateRef.current;
    const op = beginOp("boot", udid ?? null, prevState.device_name);
    // Optimistically show booting immediately before the daemon replies.
    setSessionState((prev) => ({ ...prev, pane_state: "boot", error_code: null }));
    showToast(toastMessages.booting);
    try {
      const next = await postDeviceAction(sessionId, {
        action: "boot",
        ...(udid ? { udid } : {}),
        ...(sessionTitle ? { session_title: sessionTitle } : {}),
      });
      applyServerState(next);
      if (!hasDeviceReachedTargetState("boot", next, udid)) {
        const polled = await pollUntilTargetState(op, "boot", udid);
        if (!polled.ok && !polled.cancelled) {
          const msg = polled.code === "ios_simulator.timeout" ? toastMessages.opTimeout : toastMessages.bootFailed;
          finishOpFailure(op, polled.code, msg);
          showToast(msg, "warn");
          return;
        }
        if (!polled.ok) return;
      }
      finishOpSuccess(op);
      setStreamGeneration((n) => n + 1);
      void refreshDevicesQuietly();
    } catch (error) {
      if (isAbortError(error)) return;
      const code = error instanceof IosSimApiError ? error.code : "ios_simulator.boot_failed";
      setSessionState((prev) => (prev.pane_state === "boot" ? prevState : prev));
      finishOpFailure(op, code, toastMessages.bootFailed);
      handleActionError(error, toastMessages.bootFailed);
    }
  }, [
    sessionId,
    sessionTitle,
    cancelActivePoll,
    beginOp,
    applyServerState,
    pollUntilTargetState,
    finishOpSuccess,
    finishOpFailure,
    refreshDevicesQuietly,
    handleActionError,
    showToast,
    toastMessages.booting,
    toastMessages.bootFailed,
    toastMessages.opTimeout,
  ]);

  const shutdownDevice = useCallback(async () => {
    if (isSimDevicePowerBusy(activeOpRef.current)) return;
    cancelActivePoll();
    const udid = sessionStateRef.current.device_udid ?? undefined;
    const prevState = sessionStateRef.current;
    const op = beginOp("shutdown", udid ?? null, prevState.device_name);
    try {
      const next = await postDeviceAction(sessionId, {
        action: "shutdown",
        ...(udid ? { udid } : {}),
      });
      applyServerState(next);
      if (!hasDeviceReachedTargetState("shutdown", next, udid)) {
        const polled = await pollUntilTargetState(op, "shutdown", udid);
        if (!polled.ok && !polled.cancelled) {
          const msg = polled.code === "ios_simulator.timeout" ? toastMessages.opTimeout : toastMessages.shutdownFailed;
          finishOpFailure(op, polled.code, msg);
          showToast(msg, "warn");
          return;
        }
        if (!polled.ok) return;
      }
      frameEpochRef.current += 1;
      setFrame(null);
      finishOpSuccess(op);
      showToast(toastMessages.shutdown);
      void refreshDevicesQuietly();
    } catch (error) {
      if (isAbortError(error)) return;
      const code = error instanceof IosSimApiError ? error.code : "ios_simulator.shutdown_failed";
      finishOpFailure(op, code, toastMessages.shutdownFailed);
      handleActionError(error, toastMessages.shutdownFailed);
    }
  }, [
    sessionId,
    cancelActivePoll,
    beginOp,
    applyServerState,
    pollUntilTargetState,
    finishOpSuccess,
    finishOpFailure,
    refreshDevicesQuietly,
    handleActionError,
    showToast,
    toastMessages.shutdown,
    toastMessages.shutdownFailed,
    toastMessages.opTimeout,
  ]);

  const restartDevice = useCallback(async () => {
    if (isSimDevicePowerBusy(activeOpRef.current)) return;
    cancelActivePoll();
    const udid = sessionStateRef.current.device_udid ?? undefined;
    const op = beginOp("restart", udid ?? null, sessionStateRef.current.device_name);
    showToast(toastMessages.restarting);
    try {
      const down = await postDeviceAction(sessionId, {
        action: "shutdown",
        ...(udid ? { udid } : {}),
      });
      applyServerState(down);
      if (!hasDeviceReachedTargetState("shutdown", down, udid)) {
        const polledDown = await pollUntilTargetState(op, "shutdown", udid);
        if (!polledDown.ok) {
          if (!polledDown.cancelled) {
            const msg = polledDown.code === "ios_simulator.timeout" ? toastMessages.opTimeout : toastMessages.restartFailed;
            finishOpFailure(op, polledDown.code, msg);
            showToast(msg, "warn");
          }
          return;
        }
      }
      frameEpochRef.current += 1;
      setFrame(null);
      setSessionState((prev) => ({ ...prev, pane_state: "boot", error_code: null }));
      const up = await postDeviceAction(sessionId, {
        action: "boot",
        ...(udid ? { udid } : {}),
        ...(sessionTitle ? { session_title: sessionTitle } : {}),
      });
      applyServerState(up);
      if (!hasDeviceReachedTargetState("boot", up, udid)) {
        const polledUp = await pollUntilTargetState(op, "boot", udid);
        if (!polledUp.ok) {
          if (!polledUp.cancelled) {
            const msg = polledUp.code === "ios_simulator.timeout" ? toastMessages.opTimeout : toastMessages.restartFailed;
            finishOpFailure(op, polledUp.code, msg);
            showToast(msg, "warn");
          }
          return;
        }
      }
      finishOpSuccess(op);
      setStreamGeneration((n) => n + 1);
      showToast(toastMessages.restartDone);
      void refreshDevicesQuietly();
    } catch (error) {
      if (isAbortError(error)) return;
      const code = error instanceof IosSimApiError ? error.code : "ios_simulator.restart_failed";
      finishOpFailure(op, code, toastMessages.restartFailed);
      handleActionError(error, toastMessages.restartFailed);
    }
  }, [
    sessionId,
    sessionTitle,
    cancelActivePoll,
    beginOp,
    applyServerState,
    pollUntilTargetState,
    finishOpSuccess,
    finishOpFailure,
    refreshDevicesQuietly,
    handleActionError,
    showToast,
    toastMessages.restarting,
    toastMessages.restartDone,
    toastMessages.restartFailed,
    toastMessages.opTimeout,
  ]);

  const reconnectStream = useCallback(async () => {
    if (isSimActionBusy(activeOpRef.current, "reconnect")) return;
    const udid = sessionStateRef.current.device_udid ?? undefined;
    const op = beginOp("reconnect", udid ?? null, sessionStateRef.current.device_name);
    showToast(toastMessages.reconnect);
    try {
      const next = await postDeviceAction(sessionId, {
        action: "reconnect",
        ...(udid ? { udid } : {}),
      });
      applyServerState(next);
      finishOpSuccess(op);
    } catch (error) {
      if (!isAbortError(error)) {
        const code = error instanceof IosSimApiError ? error.code : "ios_simulator.stream_disconnected";
        finishOpFailure(op, code, toastMessages.actionFailed);
      }
      handleActionError(error, toastMessages.actionFailed);
    } finally {
      setStreamGeneration((n) => n + 1);
    }
  }, [sessionId, beginOp, applyServerState, finishOpSuccess, finishOpFailure, handleActionError, showToast, toastMessages.reconnect, toastMessages.actionFailed]);

  const sendInput = useCallback(
    async (payload: InputRequestPayload) => {
      try {
        await postInput(sessionId, payload);
      } catch (error) {
        handleActionError(error, toastMessages.actionFailed);
      }
    },
    [sessionId, handleActionError, toastMessages.actionFailed],
  );

  const goHome = useCallback(async () => {
    try {
      const res = await postHardwareAction(sessionId, { action: "home" });
      const next = unwrapSessionState(res);
      if (next) applyServerState(next);
      showToast(toastMessages.home);
    } catch (error) {
      handleActionError(error, toastMessages.actionFailed);
    }
  }, [sessionId, applyServerState, handleActionError, showToast, toastMessages.home, toastMessages.actionFailed]);

  const rotate = useCallback(async () => {
    const target = sessionStateRef.current.orientation === "landscape" ? "portrait" : "landscape";
    try {
      const res = await postHardwareAction(sessionId, { action: "rotate", orientation: target });
      const next = unwrapSessionState(res);
      if (next) applyServerState(next);
    } catch (error) {
      handleActionError(error, toastMessages.actionFailed);
    }
  }, [sessionId, applyServerState, handleActionError, toastMessages.actionFailed]);

  const lockScreen = useCallback(async () => {
    try {
      const res = await postHardwareAction(sessionId, { action: "lock" });
      const next = unwrapSessionState(res);
      if (next) applyServerState(next);
      showToast(toastMessages.lock);
    } catch (error) {
      handleActionError(error, toastMessages.actionFailed);
    }
  }, [sessionId, applyServerState, handleActionError, showToast, toastMessages.lock, toastMessages.actionFailed]);

  const toggleAppearance = useCallback(async () => {
    const target = sessionStateRef.current.appearance === "dark" ? "light" : "dark";
    try {
      const res = await postHardwareAction(sessionId, { action: "appearance", appearance: target });
      const next = unwrapSessionState(res);
      if (next) applyServerState(next);
      showToast(target === "dark" ? toastMessages.appearanceDark : toastMessages.appearanceLight);
    } catch (error) {
      handleActionError(error, toastMessages.actionFailed);
    }
  }, [
    sessionId,
    applyServerState,
    handleActionError,
    showToast,
    toastMessages.appearanceDark,
    toastMessages.appearanceLight,
    toastMessages.actionFailed,
  ]);

  const captureScreenshot = useCallback(async () => {
    if (isSimCaptureBusy(activeOpRef.current)) return;
    const op = beginOp("screenshot");
    try {
      const result = await postCapture(sessionId, { action: "screenshot" });
      const current = sessionStateRef.current;
      const mimeType = result.mime_type || "image/png";
      const dataUrl = result.data_b64 ? `data:${mimeType};base64,${result.data_b64}` : undefined;
      const delivery = await deliverComposerAttachment(
        {
          kind: "screenshot",
          source: "ios-simulator",
          sessionId,
          deviceUdid: current.device_udid,
          deviceName: current.device_name,
          mimeType,
          ...(dataUrl ? { dataUrl } : {}),
          path: result.path ?? null,
          width: result.width ?? current.screen_width,
          height: result.height ?? current.screen_height,
        },
        onAttachToComposer,
      );
      if (delivery.ok) {
        finishOpSuccess(op);
        showToast(toastMessages.screenshot);
      } else {
        finishOpFailure(op, "ios_simulator.capture_failed", toastMessages.attachFailed);
        showToast(toastMessages.attachFailed, "warn");
      }
    } catch (error) {
      if (!isAbortError(error)) {
        const code = error instanceof IosSimApiError ? error.code : "ios_simulator.capture_failed";
        finishOpFailure(op, code, toastMessages.captureFailed);
      }
      handleActionError(error, toastMessages.captureFailed);
    }
  }, [
    sessionId,
    onAttachToComposer,
    beginOp,
    finishOpSuccess,
    finishOpFailure,
    handleActionError,
    showToast,
    toastMessages.screenshot,
    toastMessages.attachFailed,
    toastMessages.captureFailed,
  ]);

  const toggleRecord = useCallback(async () => {
    if (isSimCaptureBusy(activeOpRef.current)) return;
    const wasRecording = sessionStateRef.current.recording;
    const op = beginOp(wasRecording ? "record_stop" : "record_start");
    // Optimistically reflect the pending recording state so repeated clicks are blocked.
    setSessionState((prev) => ({ ...prev, recording: !wasRecording }));
    try {
      const result = await postCapture(sessionId, {
        action: wasRecording ? "record_stop" : "record_start",
      });
      setSessionState((prev) => ({
        ...prev,
        recording: typeof result.recording === "boolean" ? result.recording : !wasRecording,
      }));
      if (wasRecording) {
        const current = sessionStateRef.current;
        const mimeType = result.mime_type || "video/mp4";
        const dataUrl = result.data_b64 ? `data:${mimeType};base64,${result.data_b64}` : undefined;
        const delivery = await deliverComposerAttachment(
          {
            kind: "recording",
            source: "ios-simulator",
            sessionId,
            deviceUdid: current.device_udid,
            deviceName: current.device_name,
            mimeType,
            ...(dataUrl ? { dataUrl } : {}),
            path: result.path ?? null,
            durationMs: result.duration_ms ?? null,
          },
          onAttachToComposer,
        );
        if (delivery.ok) {
          finishOpSuccess(op);
          showToast(toastMessages.recordStop);
        } else {
          finishOpFailure(op, "ios_simulator.capture_failed", toastMessages.attachFailed);
          showToast(toastMessages.attachFailed, "warn");
        }
      } else {
        finishOpSuccess(op);
        showToast(toastMessages.recordStart);
      }
    } catch (error) {
      setSessionState((prev) => ({ ...prev, recording: wasRecording }));
      if (!isAbortError(error)) {
        const code = error instanceof IosSimApiError ? error.code : "ios_simulator.capture_failed";
        finishOpFailure(op, code, toastMessages.captureFailed);
      }
      handleActionError(error, toastMessages.captureFailed);
    }
  }, [
    sessionId,
    onAttachToComposer,
    beginOp,
    finishOpSuccess,
    finishOpFailure,
    handleActionError,
    showToast,
    toastMessages.recordStart,
    toastMessages.recordStop,
    toastMessages.attachFailed,
    toastMessages.captureFailed,
  ]);

  const addAnnotation = useCallback((shape: AnnotationShape) => {
    setAnnotations((prev) => [...prev, shape]);
  }, []);

  const undoAnnotation = useCallback(() => {
    setAnnotations((prev) => prev.slice(0, -1));
  }, []);

  const clearAnnotations = useCallback(() => {
    setAnnotations([]);
    setAnnotationNote("");
  }, []);

  const cancelAnnotation = useCallback(() => {
    setAnnotations([]);
    setAnnotationNote("");
    setMode("point");
  }, []);

  const sendAnnotation = useCallback(async () => {
    if (sendingAnnotation) return;
    setSendingAnnotation(true);
    try {
      const reqSessionId = sessionId;
      const current = sessionStateRef.current;
      const reqDeviceUdid = current.device_udid;
      const reqOrientation = current.orientation;
      const reqAnnotations = annotations;
      const trimmedNote = annotationNote.trim();
      // Capture first so annotations composite onto the matching fresh screenshot instead of a stale SSE frame.
      const capture = await postCapture(reqSessionId, {
        action: "screenshot",
        annotations: reqAnnotations,
        ...(trimmedNote.length > 0 ? { note: trimmedNote } : {}),
      });
      if (
        !mountedRef.current ||
        sessionIdRef.current !== reqSessionId ||
        sessionStateRef.current.device_udid !== reqDeviceUdid
      ) {
        return;
      }
      const captureMime = capture.mime_type || "image/png";
      const baseFrame: FramePayload | null = capture.data_b64
        ? {
            seq: frameRef.current?.seq ?? 0,
            mime_type: captureMime,
            width: capture.width ?? current.screen_width,
            height: capture.height ?? current.screen_height,
            orientation: reqOrientation,
            data_b64: capture.data_b64,
            captured_at: Date.now(),
          }
        : frameRef.current && frameRef.current.orientation === reqOrientation
          ? frameRef.current
          : null;
      const rendered = await renderAnnotatedImage(
        baseFrame,
        reqAnnotations,
        trimmedNote,
        capture.width ?? current.screen_width,
        capture.height ?? current.screen_height,
      );
      if (
        !mountedRef.current ||
        sessionIdRef.current !== reqSessionId ||
        sessionStateRef.current.device_udid !== reqDeviceUdid
      ) {
        return;
      }
      const mimeType = rendered?.mimeType ?? captureMime;
      const dataUrl =
        rendered?.dataUrl ??
        (capture.data_b64 ? `data:${mimeType};base64,${capture.data_b64}` : undefined);
      const delivery = await deliverComposerAttachment(
        {
          kind: "annotation",
          source: "ios-simulator",
          sessionId: reqSessionId,
          deviceUdid: reqDeviceUdid,
          deviceName: current.device_name,
          mimeType,
          ...(dataUrl ? { dataUrl } : {}),
          path: capture.path ?? null,
          ...(trimmedNote.length > 0 ? { note: trimmedNote } : {}),
          annotations: reqAnnotations,
          width: rendered?.width ?? capture.width ?? current.screen_width,
          height: rendered?.height ?? capture.height ?? current.screen_height,
        },
        onAttachToComposer,
      );
      if (
        !mountedRef.current ||
        sessionIdRef.current !== reqSessionId ||
        sessionStateRef.current.device_udid !== reqDeviceUdid
      ) {
        return;
      }
      if (!delivery.ok) {
        // Keep annotations, note, and mark mode intact until the host confirms delivery.
        showToast(toastMessages.attachFailed, "warn");
        return;
      }
      setAnnotations([]);
      setAnnotationNote("");
      setMode("point");
      showToast(toastMessages.markSent);
    } catch (error) {
      handleActionError(error, toastMessages.captureFailed);
    } finally {
      if (mountedRef.current) setSendingAnnotation(false);
    }
  }, [
    sendingAnnotation,
    annotationNote,
    annotations,
    sessionId,
    onAttachToComposer,
    handleActionError,
    showToast,
    toastMessages.markSent,
    toastMessages.attachFailed,
    toastMessages.captureFailed,
  ]);

  const takeover = useCallback(async () => {
    if (isSimActionBusy(activeOpRef.current, "takeover")) return;
    const op = beginOp("takeover");
    try {
      const next = await postControl(sessionId, { action: "takeover" });
      applyServerState(next);
      setHintVisible(false);
      finishOpSuccess(op);
      showToast(toastMessages.takeover);
    } catch (error) {
      if (!isAbortError(error)) {
        const code = error instanceof IosSimApiError ? error.code : "ios_simulator.action_failed";
        finishOpFailure(op, code, toastMessages.actionFailed);
      }
      handleActionError(error, toastMessages.actionFailed);
    }
  }, [sessionId, beginOp, finishOpSuccess, finishOpFailure, applyServerState, handleActionError, showToast, toastMessages.takeover, toastMessages.actionFailed]);

  const handback = useCallback(async () => {
    if (isSimActionBusy(activeOpRef.current, "handback")) return;
    const op = beginOp("handback");
    try {
      const next = await postControl(sessionId, { action: "handback" });
      applyServerState(next);
      setHintVisible(false);
      finishOpSuccess(op);
      showToast(toastMessages.handback);
    } catch (error) {
      if (!isAbortError(error)) {
        const code = error instanceof IosSimApiError ? error.code : "ios_simulator.action_failed";
        finishOpFailure(op, code, toastMessages.actionFailed);
      }
      handleActionError(error, toastMessages.actionFailed);
    }
  }, [sessionId, beginOp, finishOpSuccess, finishOpFailure, applyServerState, handleActionError, showToast, toastMessages.handback, toastMessages.actionFailed]);

  const cancelWait = useCallback(async () => {
    if (isSimActionBusy(activeOpRef.current, "cancel_wait")) return;
    const op = beginOp("cancel_wait");
    try {
      const next = await postControl(sessionId, { action: "cancel_wait" });
      applyServerState(next);
      setHintVisible(false);
      finishOpSuccess(op);
      showToast(toastMessages.cancelWait);
    } catch (error) {
      if (!isAbortError(error)) {
        const code = error instanceof IosSimApiError ? error.code : "ios_simulator.action_failed";
        finishOpFailure(op, code, toastMessages.actionFailed);
      }
      handleActionError(error, toastMessages.actionFailed);
    }
  }, [sessionId, beginOp, finishOpSuccess, finishOpFailure, applyServerState, handleActionError, showToast, toastMessages.cancelWait, toastMessages.actionFailed]);

  const retryLastError = useCallback(() => {
    const err = lastError;
    if (!err) {
      void recheck();
      return;
    }
    if (err.retryKind === "boot") void bootDevice();
    else if (err.retryKind === "shutdown") void shutdownDevice();
    else if (err.retryKind === "restart") void restartDevice();
    else if (err.retryKind === "reconnect") void reconnectStream();
    else if (err.retryKind === "screenshot") void captureScreenshot();
    else if (err.retryKind === "record_start" || err.retryKind === "record_stop") void toggleRecord();
    else if (err.retryKind === "takeover") void takeover();
    else if (err.retryKind === "handback") void handback();
    else if (err.retryKind === "cancel_wait") void cancelWait();
    else void recheck();
  }, [lastError, recheck, bootDevice, shutdownDevice, restartDevice, reconnectStream, captureScreenshot, toggleRecord, takeover, handback, cancelWait]);

  const openOwner = useCallback(() => {
    const ownerId = sessionStateRef.current.busy_owner?.session_id;
    if (ownerId) emitOpenSession(ownerId, onOpenSession);
  }, [onOpenSession]);

  const effectivePaneState: PaneState = sessionState.pane_state;
  const elapsedSec = activeOp && isActiveSimOp(activeOp) ? formatElapsedSeconds(activeOp.startedAt, clockNow) : 0;

  return {
    paneState: effectivePaneState,
    initialLoading,
    activeOp,
    lastError,
    elapsedSec,
    devices,
    sessionState,
    frame,
    zoom,
    setZoom,
    mode,
    setMode,
    menuOpen,
    setMenuOpen,
    moreOpen,
    setMoreOpen,
    hintVisible,
    setHintVisible,
    annotations,
    annotationNote,
    setAnnotationNote,
    sendingAnnotation,
    toast,
    recheck,
    selectDevice,
    bootDevice,
    shutdownDevice,
    restartDevice,
    reconnectStream,
    sendInput,
    goHome,
    rotate,
    lockScreen,
    toggleAppearance,
    captureScreenshot,
    toggleRecord,
    addAnnotation,
    undoAnnotation,
    clearAnnotations,
    cancelAnnotation,
    sendAnnotation,
    takeover,
    handback,
    cancelWait,
    retryLastError,
    clearLastError,
    openOwner,
  };
}
