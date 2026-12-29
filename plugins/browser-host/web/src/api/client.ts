import type {
  BrowserControlMode,
  BrowserControlRequest,
  BrowserControlResult,
  BrowserManagedTab,
  BrowserRuntimeStatusResponse,
  BrowserSessionState,
} from "../pages/BrowserHost/types";

export const API_PREFIX = "/api/plugins/browser-host";

const VALID_MODES = new Set<BrowserControlMode>([
  "idle",
  "agent_active",
  "awaiting_human",
  "human_takeover",
]);

export class BrowserHostApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(message: string, status: number, code: string) {
    super(message);
    this.name = "BrowserHostApiError";
    this.status = status;
    this.code = code;
  }
}

function asRecord(value: unknown): Readonly<Record<string, unknown>> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

function extractError(status: number, body: unknown): BrowserHostApiError {
  const root = asRecord(body);
  const nested = root ? asRecord(root.error) : null;
  const source = nested ?? root;
  const code =
    typeof source?.code === "string"
      ? source.code
      : typeof root?.code === "string"
        ? root.code
        : `http.${status}`;
  const message = typeof source?.message === "string" ? source.message : code;
  return new BrowserHostApiError(message, status, code);
}

function asControlMode(value: unknown): BrowserControlMode | null {
  return typeof value === "string" && VALID_MODES.has(value as BrowserControlMode)
    ? (value as BrowserControlMode)
    : null;
}

function parseTabList(raw: unknown): readonly BrowserManagedTab[] {
  if (!Array.isArray(raw)) return [];
  const out: BrowserManagedTab[] = [];
  for (const item of raw) {
    const rec = asRecord(item);
    if (!rec) continue;
    const sessionId = typeof rec.session_id === "string" ? rec.session_id.trim() : "";
    if (!sessionId) continue;
    out.push({
      session_id: sessionId,
      page_id: typeof rec.page_id === "string" ? rec.page_id : null,
      title: typeof rec.title === "string" ? rec.title : "",
      url: typeof rec.url === "string" ? rec.url : "about:blank",
      mode: asControlMode(rec.mode) ?? asControlMode(rec.state) ?? "idle",
      active: rec.active === true,
      updated_at: typeof rec.updated_at === "number" ? rec.updated_at : null,
    });
  }
  return out;
}

function parseRuntimeStatus(body: unknown): BrowserRuntimeStatusResponse {
  const rec = asRecord(body);
  const rawState = rec?.state;
  const state =
    rawState === "ready" || rawState === "degraded" || rawState === "idle" ? rawState : "idle";
  const errRec = asRecord(rec?.error);
  const tabs = parseTabList(rec?.tabs);
  const sessions = parseTabList(rec?.sessions);
  return {
    state,
    runtime_version: typeof rec?.runtime_version === "string" ? rec.runtime_version : null,
    source: typeof rec?.source === "string" ? rec.source : null,
    pipe_transport: typeof rec?.pipe_transport === "boolean" ? rec.pipe_transport : undefined,
    tcp_debug_port: typeof rec?.tcp_debug_port === "number" ? rec.tcp_debug_port : null,
    proxy_port: typeof rec?.proxy_port === "number" ? rec.proxy_port : null,
    active_sessions: typeof rec?.active_sessions === "number" ? rec.active_sessions : 0,
    active_tabs: typeof rec?.active_tabs === "number" ? rec.active_tabs : 0,
    error: errRec
      ? {
          code: typeof errRec.code === "string" ? errRec.code : undefined,
          message: typeof errRec.message === "string" ? errRec.message : undefined,
        }
      : null,
    ...(tabs.length > 0 ? { tabs } : {}),
    ...(sessions.length > 0 ? { sessions } : {}),
  };
}

export function parseSessionState(body: unknown): BrowserSessionState | null {
  const rec = asRecord(body);
  if (!rec || typeof rec.session_id !== "string") return null;
  const vp = asRecord(rec.viewport);
  const width = typeof vp?.width === "number" && vp.width > 0 ? vp.width : 1280;
  const height = typeof vp?.height === "number" && vp.height > 0 ? vp.height : 800;
  return {
    session_id: rec.session_id,
    mode: asControlMode(rec.mode) ?? "idle",
    url: typeof rec.url === "string" && rec.url.length > 0 ? rec.url : "about:blank",
    title: typeof rec.title === "string" ? rec.title : "",
    can_go_back: rec.can_go_back === true || rec.can_back === true,
    can_go_forward: rec.can_go_forward === true || rec.can_forward === true,
    viewport: { width, height },
    wait_reason: typeof rec.wait_reason === "string" ? rec.wait_reason : null,
    error_code: typeof rec.error_code === "string" ? rec.error_code : "",
    error_url: typeof rec.error_url === "string" ? rec.error_url : "",
    error_exemptable: rec.error_exemptable === true,
    updated_at: typeof rec.updated_at === "number" ? rec.updated_at : Math.floor(Date.now() / 1000),
  };
}

async function requestJson(path: string, init?: RequestInit): Promise<unknown> {
  const headers = new Headers(init?.headers);
  if (init?.body !== undefined && !headers.has("content-type")) {
    headers.set("content-type", "application/json");
  }
  const response = await fetch(`${API_PREFIX}${path}`, { ...init, headers });
  const text = await response.text();
  let parsed: unknown = null;
  if (text.length > 0) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = null;
    }
  }
  if (!response.ok) {
    // runtime-status returns 503 with a valid degraded status payload.
    if (path === "/runtime-status" && response.status === 503 && asRecord(parsed)?.state === "degraded") {
      return parsed;
    }
    throw extractError(response.status, parsed);
  }
  return parsed;
}

function sessionPath(sessionId: string): string {
  return `/sessions/${encodeURIComponent(sessionId)}`;
}

export async function fetchRuntimeStatus(signal?: AbortSignal): Promise<BrowserRuntimeStatusResponse> {
  const body = await requestJson("/runtime-status", { signal });
  return parseRuntimeStatus(body);
}

export async function postNavigate(
  sessionId: string,
  action: "goto" | "back" | "forward" | "reload" | "stop",
  url?: string,
  signal?: AbortSignal,
): Promise<BrowserSessionState | null> {
  const payload = url ? { action, url } : { action };
  const body = await requestJson(`${sessionPath(sessionId)}/navigate`, {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
  const rec = asRecord(body);
  return parseSessionState(rec?.state);
}

export async function postControl(
  sessionId: string,
  payload: BrowserControlRequest,
  signal?: AbortSignal,
): Promise<BrowserControlResult> {
  const body = await requestJson(`${sessionPath(sessionId)}/control`, {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
  const rec = asRecord(body);
  // main.py returns the takeover state dict directly; session_runtime wraps it under { ok, state }.
  const nestedState = parseSessionState(rec?.state);
  const directMode = asControlMode(rec?.state) ?? asControlMode(rec?.mode);
  return {
    mode: nestedState?.mode ?? directMode,
    sessionState: nestedState,
  };
}
