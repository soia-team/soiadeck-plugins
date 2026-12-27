import type {
  CaptureRequestPayload,
  CaptureResponse,
  ControlRequestPayload,
  DeviceRequestPayload,
  DevicesResponse,
  HardwareActionPayload,
  HardwareActionResponse,
  InputRequestPayload,
  RuntimeStatusResponse,
  SessionSimState,
} from "../pages/IosSim/types";

export const API_PREFIX = "/api/plugins/ios-simulator";

export interface ErrorEnvelope {
  readonly code?: unknown;
  readonly error_code?: unknown;
  readonly message?: unknown;
  readonly details?: unknown;
  readonly error?: unknown;
}

export class IosSimApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Readonly<Record<string, unknown>> | null;

  constructor(
    message: string,
    status: number,
    code: string,
    details: Readonly<Record<string, unknown>> | null = null,
  ) {
    super(message);
    this.name = "IosSimApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

function asRecord(value: unknown): Readonly<Record<string, unknown>> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Readonly<Record<string, unknown>>)
    : null;
}

function extractError(status: number, body: unknown): IosSimApiError {
  const root = asRecord(body);
  const nested = root ? asRecord(root.error) : null;
  const source = nested ?? root;
  const rawCode =
    typeof source?.code === "string"
      ? source.code
      : typeof source?.error_code === "string"
        ? source.error_code
        : typeof root?.error_code === "string"
          ? root.error_code
          : `http.${status}`;
  const rawMessage = typeof source?.message === "string" ? source.message : rawCode;
  const details = asRecord(source?.details) ?? asRecord(root?.details);
  return new IosSimApiError(rawMessage, status, rawCode, details);
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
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
    throw extractError(response.status, parsed);
  }
  return parsed as T;
}

function sessionPath(sessionId: string): string {
  return `/sessions/${encodeURIComponent(sessionId)}`;
}

export function fetchRuntimeStatus(signal?: AbortSignal): Promise<RuntimeStatusResponse> {
  return requestJson<RuntimeStatusResponse>("/runtime-status", { signal });
}

export function fetchDevices(refresh = false, signal?: AbortSignal): Promise<DevicesResponse> {
  const query = refresh ? "?refresh=1" : "";
  return requestJson<DevicesResponse>(`/devices${query}`, { signal });
}

export function fetchSessionState(sessionId: string, signal?: AbortSignal): Promise<SessionSimState> {
  return requestJson<SessionSimState>(`${sessionPath(sessionId)}/state`, { signal });
}

export function postDeviceAction(
  sessionId: string,
  payload: DeviceRequestPayload,
  signal?: AbortSignal,
): Promise<SessionSimState> {
  return requestJson<SessionSimState>(`${sessionPath(sessionId)}/device`, {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

export function postInput(
  sessionId: string,
  payload: InputRequestPayload,
  signal?: AbortSignal,
): Promise<SessionSimState | { ok?: boolean }> {
  return requestJson<SessionSimState | { ok?: boolean }>(`${sessionPath(sessionId)}/input`, {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

export function postHardwareAction(
  sessionId: string,
  payload: HardwareActionPayload,
  signal?: AbortSignal,
): Promise<HardwareActionResponse> {
  return requestJson<HardwareActionResponse>(`${sessionPath(sessionId)}/device-action`, {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

export function postCapture(
  sessionId: string,
  payload: CaptureRequestPayload,
  signal?: AbortSignal,
): Promise<CaptureResponse> {
  return requestJson<CaptureResponse>(`${sessionPath(sessionId)}/capture`, {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}

export function postControl(
  sessionId: string,
  payload: ControlRequestPayload,
  signal?: AbortSignal,
): Promise<SessionSimState> {
  return requestJson<SessionSimState>(`${sessionPath(sessionId)}/control`, {
    method: "POST",
    body: JSON.stringify(payload),
    signal,
  });
}
