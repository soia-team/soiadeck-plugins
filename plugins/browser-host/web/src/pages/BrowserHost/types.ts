export type BrowserRuntimeState = "idle" | "ready" | "degraded";

export type BrowserControlMode = "idle" | "agent_active" | "awaiting_human" | "human_takeover";

export interface BrowserManagedTab {
  readonly session_id: string;
  readonly page_id?: string | null;
  readonly title: string;
  readonly url: string;
  readonly mode: BrowserControlMode;
  readonly active?: boolean;
  readonly updated_at?: number | null;
}

export interface BrowserRuntimeStatusResponse {
  readonly state: BrowserRuntimeState;
  readonly runtime_version?: string | null;
  readonly source?: string | null;
  readonly pipe_transport?: boolean;
  readonly tcp_debug_port?: number | null;
  readonly proxy_port?: number | null;
  readonly active_sessions?: number;
  readonly active_tabs?: number;
  readonly error?: {
    readonly code?: string;
    readonly message?: string;
  } | null;
  readonly tabs?: readonly BrowserManagedTab[];
  readonly sessions?: readonly BrowserManagedTab[];
}

export interface BrowserViewport {
  readonly width: number;
  readonly height: number;
}

export interface BrowserSessionState {
  readonly session_id: string;
  readonly mode: BrowserControlMode;
  readonly url: string;
  readonly title: string;
  readonly can_go_back: boolean;
  readonly can_go_forward: boolean;
  readonly viewport: BrowserViewport;
  readonly wait_reason: string | null;
  readonly error_code: string;
  readonly error_url: string;
  readonly error_exemptable: boolean;
  readonly updated_at: number;
}

export interface BrowserFramePayload {
  readonly seq: number;
  readonly format: string;
  readonly data: string;
  readonly width: number | null;
  readonly height: number | null;
  readonly dropped_before: number;
}

export interface BrowserControlRequest {
  readonly action: "takeover" | "handback" | "cancel_wait";
  readonly note?: string;
}

export interface BrowserControlResult {
  readonly mode: BrowserControlMode | null;
  readonly sessionState: BrowserSessionState | null;
}

export interface ComposerAttachmentPayload {
  readonly kind: "screenshot";
  readonly source: "browser-host";
  readonly sessionId: string;
  readonly url?: string;
  readonly title?: string;
  readonly mimeType: string;
  readonly dataUrl: string;
  readonly note?: string;
  readonly width?: number | null;
  readonly height?: number | null;
}

export interface PanelNotice {
  readonly id: number;
  readonly text: string;
  readonly tone: "info" | "warn";
}
