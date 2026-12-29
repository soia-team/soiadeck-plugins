import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { fetchRuntimeStatus, postControl, postNavigate } from "../../api/client";
import { consumeBrowserStream } from "../../api/stream";
import {
  buildFrameDataUrl,
  deliverComposerAttachment,
  emitOpenSession,
  isSafeSessionId,
  type ComposerAttachCallback,
  type PanelBridgeFailureReason,
} from "./bridge";
import type {
  BrowserControlMode,
  BrowserFramePayload,
  BrowserManagedTab,
  BrowserRuntimeStatusResponse,
  BrowserSessionState,
  PanelNotice,
} from "./types";

const MAX_RECONNECT_DELAY_MS = 8000;
const BASE_RECONNECT_DELAY_MS = 1000;
const NOTICE_DURATION_MS = 4000;

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function defaultSessionState(sessionId: string): BrowserSessionState {
  return {
    session_id: sessionId,
    mode: "idle",
    url: "about:blank",
    title: "",
    can_go_back: false,
    can_go_forward: false,
    viewport: { width: 1280, height: 800 },
    wait_reason: null,
    error_code: "",
    error_url: "",
    error_exemptable: false,
    updated_at: 0,
  };
}

export interface BrowserHostNoticeMessages {
  readonly attachSuccess: string;
  readonly attachUnavailable: string;
  readonly attachError: (reason: PanelBridgeFailureReason) => string;
  readonly takeoverDone: string;
  readonly handbackDone: string;
  readonly waitCancelled: string;
  readonly actionFailed: string;
  readonly loadFailed: string;
  readonly streamLost: string;
  readonly invalidSession: string;
}

export interface UseBrowserHostOptions {
  readonly initialSessionId: string;
  readonly onAttachToComposer?: ComposerAttachCallback;
  readonly onOpenSession?: (sessionId: string) => void;
  readonly messages: BrowserHostNoticeMessages;
}

export function useBrowserHost({
  initialSessionId,
  onAttachToComposer,
  onOpenSession,
  messages,
}: UseBrowserHostOptions) {
  const safeInitial = isSafeSessionId(initialSessionId) ? initialSessionId : "default";
  const [sessionId, setSessionId] = useState<string>(safeInitial);
  const [sessionDraft, setSessionDraft] = useState<string>(safeInitial);
  const [runtimeStatus, setRuntimeStatus] = useState<BrowserRuntimeStatusResponse | null>(null);
  const [loadingRuntime, setLoadingRuntime] = useState<boolean>(true);
  const [sessionState, setSessionState] = useState<BrowserSessionState>(() =>
    defaultSessionState(safeInitial),
  );
  const [trackedTabs, setTrackedTabs] = useState<readonly BrowserManagedTab[]>([]);
  const [frame, setFrame] = useState<BrowserFramePayload | null>(null);
  const [streamConnected, setStreamConnected] = useState<boolean>(false);
  const [streamLost, setStreamLost] = useState<boolean>(false);
  const [streamGeneration, setStreamGeneration] = useState<number>(0);
  const [attachNote, setAttachNote] = useState<string>("");
  const [attaching, setAttaching] = useState<boolean>(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [notice, setNotice] = useState<PanelNotice | null>(null);

  const mountedRef = useRef<boolean>(true);
  const noticeSeqRef = useRef<number>(0);
  const noticeTimerRef = useRef<number | null>(null);
  const frameEpochRef = useRef<number>(0);
  const sessionStateRef = useRef<BrowserSessionState>(sessionState);
  sessionStateRef.current = sessionState;
  const frameRef = useRef<BrowserFramePayload | null>(frame);
  frameRef.current = frame;
  const messagesRef = useRef<BrowserHostNoticeMessages>(messages);
  messagesRef.current = messages;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
    };
  }, []);

  useEffect(() => {
    if (isSafeSessionId(initialSessionId) && initialSessionId !== sessionId) {
      setSessionId(initialSessionId);
      setSessionDraft(initialSessionId);
    }
  }, [initialSessionId]);

  const showNotice = useCallback((text: string, tone: "info" | "warn" = "info") => {
    if (!mountedRef.current) return;
    if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
    noticeSeqRef.current += 1;
    setNotice({ id: noticeSeqRef.current, text, tone });
    noticeTimerRef.current = window.setTimeout(() => {
      if (mountedRef.current) setNotice(null);
    }, NOTICE_DURATION_MS);
  }, []);

  const upsertTrackedTab = useCallback((next: BrowserSessionState) => {
    setTrackedTabs((prev) => {
      const entry: BrowserManagedTab = {
        session_id: next.session_id,
        title: next.title,
        url: next.url,
        mode: next.mode,
        active: true,
        updated_at: next.updated_at,
      };
      const others = prev
        .filter((item) => item.session_id !== next.session_id)
        .map((item) => ({ ...item, active: false }));
      return [entry, ...others];
    });
  }, []);

  const loadRuntimeStatus = useCallback(
    async (signal?: AbortSignal) => {
      setLoadingRuntime(true);
      try {
        const status = await fetchRuntimeStatus(signal);
        if (!mountedRef.current) return;
        setRuntimeStatus(status);
        const reportedTabs = status.tabs ?? status.sessions ?? [];
        if (reportedTabs.length > 0) {
          setTrackedTabs((prev) => {
            const bySession = new Map<string, BrowserManagedTab>();
            for (const item of prev) bySession.set(item.session_id, item);
            for (const item of reportedTabs) bySession.set(item.session_id, item);
            return Array.from(bySession.values());
          });
        }
      } catch (error) {
        if (isAbortError(error) || !mountedRef.current) return;
        showNotice(messagesRef.current.loadFailed, "warn");
      } finally {
        if (mountedRef.current) setLoadingRuntime(false);
      }
    },
    [showNotice],
  );

  useEffect(() => {
    const controller = new AbortController();
    void loadRuntimeStatus(controller.signal);
    return () => controller.abort();
  }, [loadRuntimeStatus, streamGeneration]);

  useEffect(() => {
    frameEpochRef.current += 1;
    setFrame(null);
    setStreamConnected(false);
    setStreamLost(false);
    setSessionState(defaultSessionState(sessionId));

    const controller = new AbortController();
    let reconnectTimer: number | null = null;
    let attempt = 0;

    const scheduleReconnect = () => {
      if (!mountedRef.current || controller.signal.aborted || reconnectTimer !== null) return;
      const delay = Math.min(
        MAX_RECONNECT_DELAY_MS,
        BASE_RECONNECT_DELAY_MS * 2 ** Math.min(attempt, 3),
      );
      attempt += 1;
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null;
        connect();
      }, delay);
    };

    const connect = () => {
      if (controller.signal.aborted) return;
      const epoch = frameEpochRef.current;
      void consumeBrowserStream(sessionId, controller.signal, {
        onOpen: () => {
          attempt = 0;
          if (mountedRef.current) {
            setStreamConnected(true);
            setStreamLost(false);
          }
        },
        onState: (next) => {
          if (!mountedRef.current || frameEpochRef.current !== epoch) return;
          setSessionState(next);
          upsertTrackedTab(next);
        },
        onFrame: (nextFrame) => {
          if (!mountedRef.current || frameEpochRef.current !== epoch) return;
          setFrame((prev) => (prev && nextFrame.seq < prev.seq ? prev : nextFrame));
        },
        onDisconnect: () => {
          if (!mountedRef.current || controller.signal.aborted) return;
          setStreamConnected(false);
          setStreamLost(true);
        },
      })
        .then(() => {
          if (!controller.signal.aborted && mountedRef.current) {
            scheduleReconnect();
          }
        })
        .catch(() => {
          if (!controller.signal.aborted && mountedRef.current) {
            setStreamConnected(false);
            setStreamLost(true);
            scheduleReconnect();
          }
        });
    };

    connect();
    return () => {
      controller.abort();
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
    };
  }, [sessionId, streamGeneration, upsertTrackedTab]);

  const previewData = useMemo(() => {
    if (!frame) return null;
    return buildFrameDataUrl(frame.format, frame.data);
  }, [frame]);

  const tabs = useMemo<readonly BrowserManagedTab[]>(() => {
    if (trackedTabs.length === 0 && runtimeStatus?.state === "idle" && sessionState.updated_at === 0) {
      return [];
    }
    const merged = trackedTabs.map((item) =>
      item.session_id === sessionId ? { ...item, active: true } : { ...item, active: false },
    );
    if (!merged.some((item) => item.session_id === sessionId)) {
      merged.unshift({
        session_id: sessionId,
        title: sessionState.title,
        url: sessionState.url,
        mode: sessionState.mode,
        active: true,
        updated_at: sessionState.updated_at,
      });
    }
    return merged;
  }, [trackedTabs, runtimeStatus?.state, sessionId, sessionState]);

  const refresh = useCallback(() => {
    setStreamGeneration((n) => n + 1);
  }, []);

  const switchSession = useCallback(
    (targetRaw: string) => {
      const target = targetRaw.trim();
      if (!isSafeSessionId(target)) {
        showNotice(messagesRef.current.invalidSession, "warn");
        return;
      }
      setSessionDraft(target);
      setSessionId(target);
      emitOpenSession(target, onOpenSession);
    },
    [onOpenSession, showNotice],
  );

  const reloadPage = useCallback(async () => {
    setBusyAction("reload");
    try {
      const next = await postNavigate(sessionId, "reload");
      if (mountedRef.current && next) {
        setSessionState(next);
        upsertTrackedTab(next);
      }
    } catch (error) {
      if (!isAbortError(error)) showNotice(messagesRef.current.actionFailed, "warn");
    } finally {
      if (mountedRef.current) setBusyAction(null);
    }
  }, [sessionId, upsertTrackedTab, showNotice]);

  const runControl = useCallback(
    async (action: "takeover" | "handback" | "cancel_wait") => {
      setBusyAction(action);
      try {
        const result = await postControl(sessionId, { action });
        if (!mountedRef.current) return;
        if (result.sessionState) {
          setSessionState(result.sessionState);
          upsertTrackedTab(result.sessionState);
        } else if (result.mode) {
          const nextMode: BrowserControlMode = result.mode;
          setSessionState((prev) => {
            const updated: BrowserSessionState = {
              ...prev,
              mode: nextMode,
              wait_reason: nextMode === "awaiting_human" ? prev.wait_reason : null,
            };
            upsertTrackedTab(updated);
            return updated;
          });
        }
        const okText =
          action === "takeover"
            ? messagesRef.current.takeoverDone
            : action === "handback"
              ? messagesRef.current.handbackDone
              : messagesRef.current.waitCancelled;
        showNotice(okText, "info");
      } catch (error) {
        if (!isAbortError(error)) showNotice(messagesRef.current.actionFailed, "warn");
      } finally {
        if (mountedRef.current) setBusyAction(null);
      }
    },
    [sessionId, upsertTrackedTab, showNotice],
  );

  const attachScreenshot = useCallback(async () => {
    if (attaching) return;
    const currentFrame = frameRef.current;
    const formatted = currentFrame ? buildFrameDataUrl(currentFrame.format, currentFrame.data) : null;
    if (!currentFrame || !formatted) {
      showNotice(messagesRef.current.attachUnavailable, "warn");
      return;
    }
    setAttaching(true);
    try {
      const currentSession = sessionStateRef.current;
      const trimmedNote = attachNote.trim();
      const delivery = await deliverComposerAttachment(
        {
          kind: "screenshot",
          source: "browser-host",
          sessionId: currentSession.session_id,
          url: currentSession.url,
          title: currentSession.title,
          mimeType: formatted.mimeType,
          dataUrl: formatted.dataUrl,
          width: currentFrame.width,
          height: currentFrame.height,
          ...(trimmedNote ? { note: trimmedNote } : {}),
        },
        onAttachToComposer,
      );
      if (!mountedRef.current) return;
      if (delivery.ok) {
        setAttachNote("");
        showNotice(messagesRef.current.attachSuccess, "info");
      } else {
        showNotice(messagesRef.current.attachError(delivery.reason), "warn");
      }
    } finally {
      if (mountedRef.current) setAttaching(false);
    }
  }, [attaching, attachNote, onAttachToComposer, showNotice]);

  return {
    sessionId,
    sessionDraft,
    setSessionDraft,
    runtimeStatus,
    loadingRuntime,
    sessionState,
    tabs,
    frame,
    previewData,
    streamConnected,
    streamLost,
    attachNote,
    setAttachNote,
    attaching,
    busyAction,
    notice,
    refresh,
    switchSession,
    reloadPage,
    runControl,
    attachScreenshot,
  };
}
