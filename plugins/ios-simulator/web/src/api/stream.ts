import { API_PREFIX } from "./client";
import type { FramePayload, HeartbeatPayload, SessionSimState } from "../pages/IosSim/types";

export interface SimulatorStreamHandlers {
  readonly onOpen?: () => void;
  readonly onState?: (state: SessionSimState) => void;
  readonly onFrame?: (frame: FramePayload) => void;
  readonly onHeartbeat?: (payload: HeartbeatPayload) => void;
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

function dispatchEvent(parsed: ParsedSseEvent, handlers: SimulatorStreamHandlers): void {
  let payload: unknown;
  try {
    payload = JSON.parse(parsed.data);
  } catch {
    return;
  }
  if (parsed.event === "state") {
    handlers.onState?.(payload as SessionSimState);
  } else if (parsed.event === "frame") {
    handlers.onFrame?.(payload as FramePayload);
  } else if (parsed.event === "heartbeat") {
    handlers.onHeartbeat?.(payload as HeartbeatPayload);
  }
}

/**
 * Subscribe to the simulator SSE stream using fetch + ReadableStream.
 * EventSource is avoided because sandboxed plugin frames proxy requests via window.fetch.
 */
export async function consumeSimulatorStream(
  sessionId: string,
  signal: AbortSignal,
  handlers: SimulatorStreamHandlers,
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
      // Stream may already be closed or errored.
    }
  }
}
