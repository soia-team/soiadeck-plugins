export type RuntimeState = "ok" | "noxcode" | "nosim" | "fail";

export type PaneState =
  | "ok"
  | "noxcode"
  | "nosim"
  | "loading"
  | "fail"
  | "boot"
  | "off"
  | "lost"
  | "busy";

export type DevicePowerState = "Booted" | "Shutdown" | "Booting" | "ShuttingDown";

export type DeviceFamily = "iphone" | "ipad";

export type Orientation = "portrait" | "landscape";

export type Appearance = "light" | "dark";

export type ControlState = "idle" | "agent_active" | "awaiting_human" | "human_takeover";

export type ZoomLevel = "fit" | "50" | "75" | "100" | "150";

export type InteractionMode = "point" | "mark";

export interface RuntimeStatusResponse {
  readonly state: RuntimeState;
  readonly platform_supported: boolean;
  readonly xcode_available: boolean;
  readonly simctl_available: boolean;
  readonly device_count: number;
  readonly error_code: string | null;
  readonly message: string | null;
}

export interface SimulatorDevice {
  readonly udid: string;
  readonly name: string;
  readonly runtime: string;
  readonly os_version: string;
  readonly state: DevicePowerState;
  readonly is_available: boolean;
  readonly device_family: DeviceFamily;
  readonly screen_width: number;
  readonly screen_height: number;
  readonly owner_session_id: string | null;
  readonly owner_session_title: string | null;
}

export interface DevicesResponse {
  readonly status: RuntimeState;
  readonly devices: readonly SimulatorDevice[];
  readonly error_code: string | null;
}

export interface BusyOwner {
  readonly session_id: string;
  readonly session_title: string | null;
}

export interface SessionSimState {
  readonly session_id: string;
  readonly pane_state: PaneState;
  readonly device_udid: string | null;
  readonly device_name: string | null;
  readonly os_version: string | null;
  readonly device_family: DeviceFamily;
  readonly screen_width: number;
  readonly screen_height: number;
  readonly orientation: Orientation;
  readonly appearance: Appearance;
  readonly recording: boolean;
  readonly recording_started_at: number | null;
  readonly control_state: ControlState;
  readonly control_reason: string | null;
  readonly agent_action: string | null;
  readonly busy_owner: BusyOwner | null;
  readonly stream_connected: boolean;
  readonly error_code: string | null;
  readonly updated_at: number;
}

export interface FramePayload {
  readonly seq: number;
  readonly mime_type: string;
  readonly width: number;
  readonly height: number;
  readonly orientation: Orientation;
  readonly data_b64: string;
  readonly captured_at: number;
}

export interface HeartbeatPayload {
  readonly ts: number;
}

export type DeviceRequestPayload =
  | { readonly action: "select"; readonly udid: string; readonly session_title?: string }
  | { readonly action: "boot"; readonly udid?: string; readonly session_title?: string }
  | { readonly action: "shutdown"; readonly udid?: string }
  | { readonly action: "release"; readonly udid?: string }
  | { readonly action: "reconnect"; readonly udid?: string };

export type InputRequestPayload =
  | { readonly type: "tap"; readonly x: number; readonly y: number }
  | {
      readonly type: "swipe";
      readonly from_x: number;
      readonly from_y: number;
      readonly to_x: number;
      readonly to_y: number;
      readonly duration_ms: number;
    }
  | { readonly type: "text"; readonly text: string; readonly submit?: boolean }
  | { readonly type: "key"; readonly key: "home" | "lock" | "return" | "backspace" };

export type HardwareActionPayload =
  | { readonly action: "home" }
  | { readonly action: "rotate"; readonly orientation: Orientation }
  | { readonly action: "lock" }
  | { readonly action: "appearance"; readonly appearance: Appearance };

export type HardwareActionResponse =
  | SessionSimState
  | { readonly ok?: boolean; readonly action?: string; readonly state?: SessionSimState };

export interface NormalizedPoint {
  readonly x: number;
  readonly y: number;
}

export interface AnnotationShape {
  readonly id: string;
  readonly kind: "ellipse" | "path";
  readonly cx?: number;
  readonly cy?: number;
  readonly rx?: number;
  readonly ry?: number;
  readonly points?: readonly NormalizedPoint[];
  readonly note?: string;
}

export interface CaptureRequestPayload {
  readonly action: "screenshot" | "record_start" | "record_stop";
  readonly annotations?: readonly AnnotationShape[];
  readonly note?: string;
}

export interface CaptureResponse {
  readonly ok?: boolean;
  readonly action?: string;
  readonly path?: string | null;
  readonly mime_type?: string | null;
  readonly data_b64?: string | null;
  readonly width?: number | null;
  readonly height?: number | null;
  readonly duration_ms?: number | null;
  readonly recording?: boolean;
  readonly error_code?: string | null;
}

export interface ControlRequestPayload {
  readonly action: "takeover" | "handback" | "cancel_wait";
  readonly note?: string;
}

export interface ComposerAttachmentPayload {
  readonly kind: "screenshot" | "annotation" | "recording";
  readonly source: "ios-simulator";
  readonly sessionId: string;
  readonly deviceUdid: string | null;
  readonly deviceName: string | null;
  readonly mimeType: string;
  readonly dataUrl?: string;
  readonly path?: string | null;
  readonly note?: string;
  readonly annotations?: readonly AnnotationShape[];
  readonly width?: number | null;
  readonly height?: number | null;
  readonly durationMs?: number | null;
}

export interface ToastNotice {
  readonly id: number;
  readonly text: string;
  readonly tone: "info" | "warn";
}
