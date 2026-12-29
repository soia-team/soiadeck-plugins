import { API_PREFIX, parseSessionState } from "./client";
import type { BrowserFramePayload, BrowserSessionState } from "../pages/BrowserHost/types";

export interface BrowserStreamHandlers {
  readonly onOpen?: () => void;
  readonly onState?: (state: BrowserSessionState) => void;
  readonly onFrame?: (frame: BrowserFramePayload) => void;
  readonly onDisconnect?: (reason: "eof" | "error") => void;
}

interface ParsedSseEvent {
  readonly event: string;
  readonly data: string;
}

function parseSseBlock(block: string): ParsedSseEvent | null {
  let event = "message";
  const dataLines: string[] = [];
  for (const rawLine of block.split("\n")) {
    const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
    if (line.length === 0 || line.startsWith(":")) continue;
    const sep = line.indexOf(":");
    const field = sep === -1 ? line : line.slice(0, sep);
    let value = sep === -1 ? "" : line.slice(sep + 1);
    if (value.startsWith(" ")) value = value.slice(1);
    if (field === "event") event = value;
    else if (field === "data") dataLines.push(value);
  }
  if (dataLines.length === 0) return null;
  return { event, data: dataLines.join("\n") };
}

function parseFrame(payload: unknown): BrowserFramePayload | null {
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) return null;
  const rec = payload as Record<string, unknown>;
  if (typeof rec.data !== "string" || rec.data.length === 0) return null;
  const width =
    typeof rec.width === "number" && rec.width > 0
      ? rec.width
      : typeof rec.viewport_width === "number" && rec.viewport_width > 0
        ? rec.viewport_width
        : null;
  const height =
    typeof rec.height === "number" && rec.height > 0
      ? rec.height
      : typeof rec.viewport_height === "number" && rec.viewport_height > 0
        ? rec.viewport_height
        : null;
  return {
    seq: typeof rec.seq === "number" ? rec.seq : 0,
    format: typeof rec.format === "string" ? rec.format : "jpeg",
    data: rec.data,
    width,
    height,
    dropped_before: typeof rec.dropped_before === "number" ? rec.dropped_before : 0,
  };
}

function dispatchEvent(parsed: ParsedSseEvent, handlers: BrowserStreamHandlers): void {
  let payload: unknown;
  try {
    payload = JSON.parse(parsed.data);
  } catch {
    return;
  }
  if (parsed.event === "state") {
    const state = parseSessionState(payload);
    if (state) handlers.onState?.(state);
  } else if (parsed.event === "frame") {
    const frame = parseFrame(payload);
    if (frame) handlers.onFrame?.(frame);
  }
}

/**
 * Subscribe to browser-host SSE updates via fetch + ReadableStream.
 * EventSource is avoided because sandboxed plugin frames proxy requests via window.fetch.
 */
export async function consumeBrowserStream(
  sessionId: string,
  signal: AbortSignal,
  handlers: BrowserStreamHandlers,
): Promise<void> {
  const url = `${API_PREFIX}/sessions/${encodeURIComponent(sessionId)}/stream`;
  const response = await fetch(url, {
    method: "GET",
    headers: { accept: "text/event-stream" },
    signal,
  });
  if (!response.ok || !response.body) {
    throw new Error(`stream_http_${response.status}`);
  }
  handlers.onOpen?.();

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) {
        if (buffer.trim().length > 0) {
          const tail = parseSseBlock(buffer);
          if (tail) dispatchEvent(tail, handlers);
        }
        if (!signal.aborted) handlers.onDisconnect?.("eof");
        return;
      }
      buffer += decoder.decode(value, { stream: true });
      const normalized = buffer.replace(/\r\n/g, "\n");
      let boundary = normalized.indexOf("\n\n");
      let cursor = 0;
      while (boundary !== -1) {
        const block = normalized.slice(cursor, boundary);
        cursor = boundary + 2;
        if (block.trim().length > 0) {
          const parsed = parseSseBlock(block);
          if (parsed) dispatchEvent(parsed, handlers);
        }
        boundary = normalized.indexOf("\n\n", cursor);
      }
      buffer = normalized.slice(cursor);
    }
  } catch (error) {
    if (signal.aborted) return;
    handlers.onDisconnect?.("error");
    throw error;
  } finally {
    try {
      await reader.cancel();
    } catch {
      // Stream may already be closed or aborted.
    }
  }
}
