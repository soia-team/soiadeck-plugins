import {
  useRef,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
} from "react";
import { Button, Spinner } from "@soiadeck/ui-system-ts";
import * as stylex from "@stylexjs/stylex";
import { iosSimStyles as styles } from "./iossim.stylex";
import { SimAnnotationOverlay } from "./SimAnnotationOverlay";
import { SimCtlHint } from "./SimCtlBar";
import type { SimDisplayStatus } from "./sim-lifecycle";
import { LockIcon, PowerIcon, WarnIcon } from "./SimIcons";
import type {
  AnnotationShape,
  Appearance,
  ControlState,
  DeviceFamily,
  FramePayload,
  InputRequestPayload,
  InteractionMode,
  Orientation,
  PaneState,
  ZoomLevel,
} from "./types";

function clamp01(value: number): number {
  return Math.max(0, Math.min(1, value));
}

function pointFromEvent(event: ReactPointerEvent<HTMLDivElement>): { x: number; y: number } {
  const rect = event.currentTarget.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return { x: 0, y: 0 };
  return {
    x: clamp01((event.clientX - rect.left) / rect.width),
    y: clamp01((event.clientY - rect.top) / rect.height),
  };
}

export interface SimDeviceFrameLabels {
  readonly screenLabel: string;
  readonly waitingFrame: string;
  readonly loadingBody: string;
  readonly bootTitle: string;
  readonly bootBody: string;
  readonly shuttingDownTitle: string;
  readonly shuttingDownBody: string;
  readonly restartingTitle: string;
  readonly restartingBody: string;
  readonly elapsedHint: string;
  readonly lostTitle: string;
  readonly lostBody: string;
  readonly lostAction: string;
  readonly busyTitle: string;
  readonly busyBody: string;
  readonly busySwitch: string;
  readonly busyOpenOwner: string;
  readonly offTitle: string;
  readonly offAction: string;
  readonly ctlHint: string;
}

export interface SimDeviceFrameProps {
  readonly paneState: PaneState;
  readonly displayStatus: SimDisplayStatus;
  readonly elapsedSec?: number;
  readonly powerBusy?: boolean;
  readonly reconnecting?: boolean;
  readonly deviceFamily: DeviceFamily;
  readonly orientation: Orientation;
  readonly appearance: Appearance;
  readonly zoom: ZoomLevel;
  readonly controlState: ControlState;
  readonly mode: InteractionMode;
  readonly frame: FramePayload | null;
  readonly hintVisible: boolean;
  readonly annotations: readonly AnnotationShape[];
  readonly annotationNote: string;
  readonly labels: SimDeviceFrameLabels;
  readonly onInput: (payload: InputRequestPayload) => void;
  readonly onBlockedClick: () => void;
  readonly onDismissHint: () => void;
  readonly onReconnect: () => void;
  readonly onSwitchDevice: () => void;
  readonly onOpenOwner: () => void;
  readonly onBoot: () => void;
  readonly onAddAnnotation: (shape: AnnotationShape) => void;
}

export function SimDeviceFrame({
  paneState,
  displayStatus,
  elapsedSec = 0,
  powerBusy = false,
  reconnecting = false,
  deviceFamily,
  orientation,
  appearance,
  zoom,
  controlState,
  mode,
  frame,
  hintVisible,
  annotations,
  annotationNote,
  labels,
  onInput,
  onBlockedClick,
  onDismissHint,
  onReconnect,
  onSwitchDevice,
  onOpenOwner,
  onBoot,
  onAddAnnotation,
}: SimDeviceFrameProps) {
  const gestureRef = useRef<{
    clientX: number;
    clientY: number;
    x: number;
    y: number;
    startedAt: number;
  } | null>(null);

  const live = paneState === "ok";
  const blocked = controlState === "agent_active" || controlState === "awaiting_human";
  const takingOver = controlState === "human_takeover";
  const isLandscape = orientation === "landscape";
  const isIpad = deviceFamily === "ipad";
  const isScrollable = zoom === "100" || zoom === "150";

  const frameSizeStyle = isIpad
    ? isLandscape
      ? styles.deviceLandscapeIpad
      : styles.devicePortraitIpad
    : isLandscape
      ? styles.deviceLandscapeIphone
      : styles.devicePortraitIphone;

  const zoomStyle =
    zoom === "50"
      ? isLandscape
        ? styles.zoom50Landscape
        : styles.zoom50Portrait
      : zoom === "75"
        ? isLandscape
          ? styles.zoom75Landscape
          : styles.zoom75Portrait
        : zoom === "100"
          ? isLandscape
            ? styles.zoom100Landscape
            : styles.zoom100Portrait
          : zoom === "150"
            ? isLandscape
              ? styles.zoom150Landscape
              : styles.zoom150Portrait
            : null;

  const handlePointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!live || mode === "mark") return;
    if (blocked) {
      onBlockedClick();
      return;
    }
    const point = pointFromEvent(event);
    gestureRef.current = {
      clientX: event.clientX,
      clientY: event.clientY,
      x: point.x,
      y: point.y,
      startedAt: Date.now(),
    };
    event.currentTarget.setPointerCapture(event.pointerId);
    event.currentTarget.focus();
  };

  const handlePointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    const start = gestureRef.current;
    gestureRef.current = null;
    if (!start || !live || blocked || mode === "mark") return;
    const end = pointFromEvent(event);
    const dx = event.clientX - start.clientX;
    const dy = event.clientY - start.clientY;
    if (Math.hypot(dx, dy) < 10) {
      onInput({ type: "tap", x: end.x, y: end.y });
      return;
    }
    const durationMs = Math.max(80, Math.min(2000, Date.now() - start.startedAt));
    onInput({
      type: "swipe",
      from_x: start.x,
      from_y: start.y,
      to_x: end.x,
      to_y: end.y,
      duration_ms: durationMs,
    });
  };

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    if (!live || mode === "mark") return;
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (blocked) {
      if (event.key === "Enter" || event.key === " " || event.key.length === 1) {
        onBlockedClick();
      }
      return;
    }
    if (event.key === "Enter") {
      event.preventDefault();
      onInput({ type: "key", key: "return" });
    } else if (event.key === "Backspace") {
      event.preventDefault();
      onInput({ type: "key", key: "backspace" });
    } else if (event.key.length === 1) {
      event.preventDefault();
      onInput({ type: "text", text: event.key, submit: false });
    }
  };

  const frameSrc = frame?.data_b64
    ? `data:${frame.mime_type || "image/png"};base64,${frame.data_b64}`
    : null;

  return (
    <div {...stylex.props(styles.frameViewport, isScrollable && styles.frameViewportScrollable)}>
      <div
        {...stylex.props(
          styles.deviceFrame,
          frameSizeStyle,
          zoomStyle,
          takingOver && styles.deviceFrameTakeover,
          live && mode === "mark" && styles.deviceFrameMarking,
        )}
        tabIndex={live ? 0 : -1}
        aria-label={labels.screenLabel}
        onKeyDown={handleKeyDown}
        data-testid="ios-device-frame"
      >
        <div
          {...stylex.props(styles.screen, appearance === "dark" && styles.screenDark)}
          onPointerDown={handlePointerDown}
          onPointerUp={handlePointerUp}
          onPointerCancel={() => {
            gestureRef.current = null;
          }}
        >
          {frameSrc ? (
            <img src={frameSrc} alt={labels.screenLabel} {...stylex.props(styles.screenImage)} draggable={false} />
          ) : live ? (
            <div {...stylex.props(styles.screenWaiting)}>
              <Spinner size="sm" aria-hidden="true" />
              <span>{labels.waitingFrame}</span>
            </div>
          ) : null}

          {paneState === "loading" ? (
            <div {...stylex.props(styles.overlay)} role="status" data-testid="ios-state-loading">
              <Spinner size="sm" aria-hidden="true" />
              <span>{labels.loadingBody}</span>
            </div>
          ) : null}

          {paneState === "boot" || displayStatus === "booting" ? (
            <div {...stylex.props(styles.overlay)} role="status" aria-live="polite" data-testid="ios-state-boot">
              <Spinner size="sm" aria-hidden="true" />
              <span>{labels.bootTitle}</span>
              <span {...stylex.props(styles.overlayHint)}>
                {elapsedSec > 0 ? `${labels.bootBody} · ${labels.elapsedHint}` : labels.bootBody}
              </span>
            </div>
          ) : null}

          {displayStatus === "shutting_down" ? (
            <div {...stylex.props(styles.overlay)} role="status" aria-live="polite" data-testid="ios-state-shutdown">
              <Spinner size="sm" aria-hidden="true" />
              <span>{labels.shuttingDownTitle}</span>
              <span {...stylex.props(styles.overlayHint)}>
                {elapsedSec > 0 ? `${labels.shuttingDownBody} · ${labels.elapsedHint}` : labels.shuttingDownBody}
              </span>
            </div>
          ) : null}

          {displayStatus === "restarting" ? (
            <div {...stylex.props(styles.overlay)} role="status" aria-live="polite" data-testid="ios-state-restart">
              <Spinner size="sm" aria-hidden="true" />
              <span>{labels.restartingTitle}</span>
              <span {...stylex.props(styles.overlayHint)}>
                {elapsedSec > 0 ? `${labels.restartingBody} · ${labels.elapsedHint}` : labels.restartingBody}
              </span>
            </div>
          ) : null}

          {paneState === "lost" && displayStatus !== "booting" && displayStatus !== "shutting_down" && displayStatus !== "restarting" ? (
            <div {...stylex.props(styles.overlay)} role="alert" data-testid="ios-state-lost">
              {reconnecting ? <Spinner size="sm" aria-hidden="true" /> : <WarnIcon size={18} />}
              <span>{labels.lostTitle}</span>
              <span {...stylex.props(styles.overlayHint)}>{labels.lostBody}</span>
              <div {...stylex.props(styles.overlayActions)}>
                <Button
                  size="sm"
                  variant="secondary"
                  label={labels.lostAction}
                  disabled={reconnecting || powerBusy}
                  isLoading={reconnecting}
                  onClick={onReconnect}
                />
              </div>
            </div>
          ) : null}

          {paneState === "busy" && displayStatus !== "booting" && displayStatus !== "shutting_down" && displayStatus !== "restarting" ? (
            <div {...stylex.props(styles.overlay)} role="alert" data-testid="ios-state-busy">
              <LockIcon size={18} />
              <span>{labels.busyTitle}</span>
              <span {...stylex.props(styles.overlayHint)}>{labels.busyBody}</span>
              <div {...stylex.props(styles.overlayActions)}>
                <Button
                  size="sm"
                  variant="secondary"
                  label={labels.busySwitch}
                  disabled={powerBusy}
                  onClick={onSwitchDevice}
                />
                <Button size="sm" variant="ghost" label={labels.busyOpenOwner} onClick={onOpenOwner} />
              </div>
            </div>
          ) : null}

          {paneState === "off" && displayStatus !== "booting" && displayStatus !== "shutting_down" && displayStatus !== "restarting" ? (
            <div {...stylex.props(styles.overlay)} role="status" data-testid="ios-state-off">
              <PowerIcon size={18} />
              <span>{labels.offTitle}</span>
              <div {...stylex.props(styles.overlayActions)}>
                <Button
                  size="sm"
                  variant="primary"
                  label={labels.offAction}
                  disabled={powerBusy}
                  isLoading={powerBusy}
                  onClick={onBoot}
                />
              </div>
            </div>
          ) : null}

          {live && mode === "mark" ? (
            <SimAnnotationOverlay
              annotations={annotations}
              note={annotationNote}
              onAddAnnotation={onAddAnnotation}
            />
          ) : null}

          {live && hintVisible ? <SimCtlHint label={labels.ctlHint} onClose={onDismissHint} /> : null}
        </div>
      </div>
    </div>
  );
}
