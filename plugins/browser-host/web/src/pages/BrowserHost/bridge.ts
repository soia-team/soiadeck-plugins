import type { ComposerAttachmentPayload } from "./types";

export type PanelBridgeMessage =
  | {
      readonly t: "composer-attach";
      readonly sessionId: string;
      readonly fileName: string;
      readonly mimeType: string;
      readonly dataBase64: string;
      readonly text?: string;
    }
  | { readonly t: "open-session"; readonly sessionId: string };

export type PanelBridgeFailureReason =
  | "no_host_bridge"
  | "invalid_payload"
  | "unconfirmed"
  | "rejected"
  | "send_failed"
  | "timeout";

export type PanelBridgeDeliveryResult =
  | { readonly ok: true }
  | { readonly ok: false; readonly reason: PanelBridgeFailureReason };

export type PanelBridgeSender = (message: PanelBridgeMessage) => boolean | void | Promise<boolean | void>;
export type ComposerAttachCallback = (
  attachment: ComposerAttachmentPayload,
) => boolean | void | Promise<boolean | void>;

const DEFAULT_ATTACH_ACK_TIMEOUT_MS = 3000;
const ALLOWED_PANEL_ATTACH_MIME_TYPES = new Set(["image/png", "image/jpeg", "image/webp"]);
const SAFE_PANEL_SESSION_ID_RE = /^[A-Za-z0-9._-]{1,128}$/;
const SAFE_PANEL_FILE_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._ -]{0,127}$/;
const PANEL_BASE64_BODY_RE = /^[A-Za-z0-9+/]+={0,2}$/;
const MAX_PANEL_ATTACH_BASE64_CHARS = 950_000;
const MAX_PANEL_ATTACH_TEXT_CHARS = 4_000;

let activePanelBridgeSender: PanelBridgeSender | null = null;

/** Register the host-managed MessageChannel sender for PluginFrame panel events. */
export function setPanelBridgeSender(sender: PanelBridgeSender | null): void {
  activePanelBridgeSender = sender;
}

export function isSafeSessionId(raw: string): boolean {
  return SAFE_PANEL_SESSION_ID_RE.test(raw) && !raw.includes("..");
}

export function normalizeImageMimeType(format: string | null | undefined): string | null {
  const lowered = String(format ?? "").trim().toLowerCase();
  if (lowered === "jpeg" || lowered === "jpg" || lowered === "image/jpeg") return "image/jpeg";
  if (lowered === "png" || lowered === "image/png") return "image/png";
  if (lowered === "webp" || lowered === "image/webp") return "image/webp";
  return null;
}

export function buildFrameDataUrl(format: string, base64Data: string): {
  readonly mimeType: string;
  readonly dataUrl: string;
} | null {
  const mimeType = normalizeImageMimeType(format);
  if (!mimeType) return null;
  const body = String(base64Data ?? "").replace(/\s+/g, "");
  if (
    !body ||
    body.length > MAX_PANEL_ATTACH_BASE64_CHARS ||
    body.length % 4 !== 0 ||
    !PANEL_BASE64_BODY_RE.test(body)
  ) {
    return null;
  }
  return { mimeType, dataUrl: `data:${mimeType};base64,${body}` };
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

function toBase64Body(dataUrl: string | undefined): string | null {
  if (!dataUrl) return null;
  const commaIdx = dataUrl.indexOf(",");
  if (commaIdx <= 0) return null;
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

function buildComposerAttachFileName(mimeType: string): string {
  const ext = mimeType === "image/jpeg" ? "jpg" : mimeType === "image/webp" ? "webp" : "png";
  const candidate = `browser-host-screenshot.${ext}`;
  return SAFE_PANEL_FILE_NAME_RE.test(candidate) && !candidate.includes("..")
    ? candidate
    : "browser-host-screenshot.png";
}

/** Build a validated PluginFrame composer-attach message matching host frame limits. */
export function createPanelComposerAttachMessage(
  payload: ComposerAttachmentPayload,
): Extract<PanelBridgeMessage, { t: "composer-attach" }> | null {
  if (!isSafeSessionId(payload.sessionId)) return null;
  const mimeType = normalizeImageMimeType(payload.mimeType);
  if (!mimeType || !ALLOWED_PANEL_ATTACH_MIME_TYPES.has(mimeType)) return null;
  const header = payload.dataUrl.slice(0, payload.dataUrl.indexOf(",")).toLowerCase();
  if (header !== `data:${mimeType};base64`) return null;
  const dataBase64 = toBase64Body(payload.dataUrl);
  if (!dataBase64) return null;
  const sanitizedText = payload.note
    ? stripDisallowedControlChars(payload.note).slice(0, MAX_PANEL_ATTACH_TEXT_CHARS).trim()
    : "";
  return {
    t: "composer-attach",
    sessionId: payload.sessionId,
    fileName: buildComposerAttachFileName(mimeType),
    mimeType,
    dataBase64,
    ...(sanitizedText ? { text: sanitizedText } : {}),
  };
}

async function awaitAttachConfirmation(
  invoke: () => boolean | void | Promise<boolean | void>,
  timeoutMs: number,
): Promise<PanelBridgeDeliveryResult> {
  let timer: ReturnType<typeof setTimeout> | null = null;
  try {
    const outcome = await Promise.race<
      { readonly kind: "settled"; readonly value: boolean | void } | { readonly kind: "timeout" }
    >([
      Promise.resolve()
        .then(() => invoke())
        .then((value) => ({ kind: "settled" as const, value })),
      new Promise<{ readonly kind: "timeout" }>((resolve) => {
        timer = setTimeout(() => resolve({ kind: "timeout" }), Math.max(50, timeoutMs));
      }),
    ]);
    if (outcome.kind === "timeout") return { ok: false, reason: "timeout" };
    if (outcome.value === true) return { ok: true };
    if (outcome.value === false) return { ok: false, reason: "rejected" };
    return { ok: false, reason: "unconfirmed" };
  } catch {
    return { ok: false, reason: "send_failed" };
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

/**
 * Deliver a composer attachment and report success only on explicit host confirmation.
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
  if (!message) {
    return { ok: false, reason: "invalid_payload" };
  }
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
    return awaitAttachConfirmation(() => sender(message), timeoutMs);
  }
  return awaitAttachConfirmation(() => callback!(payload), timeoutMs);
}

export function emitOpenSession(sessionId: string, callback?: (targetSessionId: string) => void): void {
  if (!isSafeSessionId(sessionId)) return;
  callback?.(sessionId);
  if (activePanelBridgeSender) {
    activePanelBridgeSender({ t: "open-session", sessionId });
  }
}
