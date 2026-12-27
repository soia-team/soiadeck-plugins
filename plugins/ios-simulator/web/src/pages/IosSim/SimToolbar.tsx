import { useEffect } from "react";
import * as stylex from "@stylexjs/stylex";
import { iosSimStyles as styles } from "./iossim.stylex";
import {
  HandIcon,
  HomeIcon,
  LockIcon,
  MoonIcon,
  MoreIcon,
  PencilIcon,
  PhotoIcon,
  PowerIcon,
  RecIcon,
  RotIcon,
  StopSquareIcon,
  SunIcon,
} from "./SimIcons";
import type { Appearance, InteractionMode, Orientation } from "./types";

export interface SimToolbarLabels {
  readonly toolbarLabel: string;
  readonly home: string;
  readonly rotate: string;
  readonly screenshot: string;
  readonly record: string;
  readonly recordStop: string;
  readonly point: string;
  readonly mark: string;
  readonly more: string;
  readonly lock: string;
  readonly appearanceDark: string;
  readonly appearanceLight: string;
  readonly shutdown: string;
}

export interface SimToolbarProps {
  readonly orientation: Orientation;
  readonly appearance: Appearance;
  readonly recording: boolean;
  readonly mode: InteractionMode;
  readonly blocked: boolean;
  readonly moreOpen: boolean;
  readonly labels: SimToolbarLabels;
  readonly onHome: () => void;
  readonly onRotate: () => void;
  readonly onScreenshot: () => void;
  readonly onToggleRecord: () => void;
  readonly onSetMode: (mode: InteractionMode) => void;
  readonly onToggleMore: () => void;
  readonly onCloseMore: () => void;
  readonly onLock: () => void;
  readonly onToggleAppearance: () => void;
  readonly onShutdown: () => void;
}

export function SimToolbar({
  orientation,
  appearance,
  recording,
  mode,
  blocked,
  moreOpen,
  labels,
  onHome,
  onRotate,
  onScreenshot,
  onToggleRecord,
  onSetMode,
  onToggleMore,
  onCloseMore,
  onLock,
  onToggleAppearance,
  onShutdown,
}: SimToolbarProps) {
  useEffect(() => {
    if (!moreOpen) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseMore();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [moreOpen, onCloseMore]);

  const isLandscape = orientation === "landscape";
  const isDark = appearance === "dark";

  return (
    <div {...stylex.props(styles.toolbar)} role="toolbar" aria-label={labels.toolbarLabel} data-testid="ios-toolbar">
      <button
        type="button"
        {...stylex.props(styles.toolButton)}
        title={labels.home}
        aria-label={labels.home}
        disabled={blocked}
        onClick={onHome}
      >
        <HomeIcon size={16} />
      </button>
      <button
        type="button"
        {...stylex.props(styles.toolButton, isLandscape && styles.toolButtonActive)}
        title={labels.rotate}
        aria-label={labels.rotate}
        aria-pressed={isLandscape || undefined}
        disabled={blocked}
        onClick={onRotate}
        data-testid="ios-tool-rotate"
      >
        <RotIcon size={16} />
      </button>
      <button
        type="button"
        {...stylex.props(styles.toolButton)}
        title={labels.screenshot}
        aria-label={labels.screenshot}
        onClick={onScreenshot}
        data-testid="ios-tool-screenshot"
      >
        <PhotoIcon size={16} />
      </button>
      <button
        type="button"
        {...stylex.props(styles.toolButton, recording && styles.toolButtonRecording)}
        title={recording ? labels.recordStop : labels.record}
        aria-label={recording ? labels.recordStop : labels.record}
        aria-pressed={recording || undefined}
        onClick={onToggleRecord}
        data-testid="ios-tool-record"
      >
        {recording ? <StopSquareIcon size={16} /> : <RecIcon size={16} />}
      </button>

      <span {...stylex.props(styles.toolSeparator)} aria-hidden="true" />

      <button
        type="button"
        {...stylex.props(styles.toolButton, mode === "point" && styles.toolButtonActive)}
        title={labels.point}
        aria-label={labels.point}
        aria-pressed={mode === "point" || undefined}
        disabled={blocked}
        onClick={() => onSetMode("point")}
        data-testid="ios-tool-point"
      >
        <HandIcon size={16} />
      </button>
      <button
        type="button"
        {...stylex.props(styles.toolButton, mode === "mark" && styles.toolButtonActive)}
        title={labels.mark}
        aria-label={labels.mark}
        aria-pressed={mode === "mark" || undefined}
        onClick={() => onSetMode(mode === "mark" ? "point" : "mark")}
        data-testid="ios-tool-mark"
      >
        <PencilIcon size={16} />
      </button>

      <span {...stylex.props(styles.toolSeparator)} aria-hidden="true" />

      <span {...stylex.props(styles.menuWrap)}>
        <button
          type="button"
          {...stylex.props(styles.toolButton, moreOpen && styles.toolButtonActive)}
          title={labels.more}
          aria-label={labels.more}
          aria-expanded={moreOpen}
          aria-haspopup="menu"
          onClick={onToggleMore}
          data-testid="ios-tool-more"
        >
          <MoreIcon size={16} />
        </button>
        {moreOpen ? (
          <>
            <span {...stylex.props(styles.scrim)} onClick={onCloseMore} aria-hidden="true" />
            <div {...stylex.props(styles.menu, styles.menuUp)} role="menu" data-testid="ios-more-menu">
              <button
                type="button"
                role="menuitem"
                {...stylex.props(styles.menuItem)}
                onClick={() => {
                  onCloseMore();
                  onLock();
                }}
              >
                <LockIcon size={15} />
                <span {...stylex.props(styles.grow)}>{labels.lock}</span>
              </button>
              <button
                type="button"
                role="menuitem"
                {...stylex.props(styles.menuItem)}
                onClick={() => {
                  onCloseMore();
                  onToggleAppearance();
                }}
              >
                {isDark ? <SunIcon size={15} /> : <MoonIcon size={15} />}
                <span {...stylex.props(styles.grow)}>
                  {isDark ? labels.appearanceLight : labels.appearanceDark}
                </span>
              </button>
              <div {...stylex.props(styles.menuDivider)} role="separator" />
              <button
                type="button"
                role="menuitem"
                {...stylex.props(styles.menuItem, styles.menuItemDanger)}
                onClick={() => {
                  onCloseMore();
                  onShutdown();
                }}
              >
                <PowerIcon size={15} />
                <span {...stylex.props(styles.grow)}>{labels.shutdown}</span>
              </button>
            </div>
          </>
        ) : null}
      </span>
    </div>
  );
}
