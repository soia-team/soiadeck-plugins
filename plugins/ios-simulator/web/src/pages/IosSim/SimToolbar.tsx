import { useEffect } from "react";
import { Button, IconButton } from "@soiadeck/ui-system-ts";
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
  RestartIcon,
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
  readonly restart: string;
  readonly shutdown: string;
}

export interface SimToolbarProps {
  readonly orientation: Orientation;
  readonly appearance: Appearance;
  readonly recording: boolean;
  readonly mode: InteractionMode;
  readonly blocked: boolean;
  readonly captureBusy?: boolean;
  readonly powerBusy?: boolean;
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
  readonly onRestart: () => void;
  readonly onShutdown: () => void;
}

export function SimToolbar({
  orientation,
  appearance,
  recording,
  mode,
  blocked,
  captureBusy = false,
  powerBusy = false,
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
  onRestart,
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
      <IconButton
        size="sm"
        variant="ghost"
        xstyle={styles.toolButton}
        label={labels.home}
        icon={<HomeIcon size={16} />}
        disabled={blocked || powerBusy}
        onClick={onHome}
      />
      <IconButton
        size="sm"
        variant="ghost"
        xstyle={[styles.toolButton, isLandscape && styles.toolButtonActive]}
        label={labels.rotate}
        isActive={isLandscape}
        icon={<RotIcon size={16} />}
        disabled={blocked || powerBusy}
        onClick={onRotate}
        data-testid="ios-tool-rotate"
      />
      <IconButton
        size="sm"
        variant="ghost"
        xstyle={styles.toolButton}
        label={labels.screenshot}
        icon={<PhotoIcon size={16} />}
        disabled={captureBusy || powerBusy}
        pending={captureBusy}
        onClick={onScreenshot}
        data-testid="ios-tool-screenshot"
      />
      <IconButton
        size="sm"
        variant="ghost"
        xstyle={[styles.toolButton, recording && styles.toolButtonRecording]}
        label={recording ? labels.recordStop : labels.record}
        isActive={recording}
        icon={recording ? <StopSquareIcon size={16} /> : <RecIcon size={16} />}
        disabled={captureBusy || powerBusy}
        pending={captureBusy}
        onClick={onToggleRecord}
        data-testid="ios-tool-record"
      />

      <span {...stylex.props(styles.toolSeparator)} aria-hidden="true" />

      <IconButton
        size="sm"
        variant="ghost"
        xstyle={[styles.toolButton, mode === "point" && styles.toolButtonActive]}
        label={labels.point}
        isActive={mode === "point"}
        icon={<HandIcon size={16} />}
        disabled={blocked || powerBusy}
        onClick={() => onSetMode("point")}
        data-testid="ios-tool-point"
      />
      <IconButton
        size="sm"
        variant="ghost"
        xstyle={[styles.toolButton, mode === "mark" && styles.toolButtonActive]}
        label={labels.mark}
        isActive={mode === "mark"}
        icon={<PencilIcon size={16} />}
        disabled={powerBusy}
        onClick={() => onSetMode(mode === "mark" ? "point" : "mark")}
        data-testid="ios-tool-mark"
      />

      <span {...stylex.props(styles.toolSeparator)} aria-hidden="true" />

      <span {...stylex.props(styles.menuWrap)}>
        <IconButton
          size="sm"
          variant="ghost"
          xstyle={[styles.toolButton, moreOpen && styles.toolButtonActive]}
          label={labels.more}
          aria-expanded={moreOpen}
          aria-haspopup="menu"
          icon={<MoreIcon size={16} />}
          disabled={powerBusy}
          onClick={onToggleMore}
          data-testid="ios-tool-more"
        />
        {moreOpen ? (
          <>
            <span {...stylex.props(styles.scrim)} onClick={onCloseMore} aria-hidden="true" />
            <div {...stylex.props(styles.menu, styles.menuUp)} role="menu" data-testid="ios-more-menu">
              <Button
                size="sm"
                variant="ghost"
                role="menuitem"
                xstyle={styles.menuItem}
                leading={<LockIcon size={15} />}
                disabled={powerBusy}
                onClick={() => {
                  onCloseMore();
                  onLock();
                }}
              >
                <span {...stylex.props(styles.grow)}>{labels.lock}</span>
              </Button>
              <Button
                size="sm"
                variant="ghost"
                role="menuitem"
                xstyle={styles.menuItem}
                leading={isDark ? <SunIcon size={15} /> : <MoonIcon size={15} />}
                disabled={powerBusy}
                onClick={() => {
                  onCloseMore();
                  onToggleAppearance();
                }}
              >
                <span {...stylex.props(styles.grow)}>
                  {isDark ? labels.appearanceLight : labels.appearanceDark}
                </span>
              </Button>
              <Button
                size="sm"
                variant="ghost"
                role="menuitem"
                xstyle={styles.menuItem}
                leading={<RestartIcon size={15} />}
                disabled={powerBusy}
                onClick={() => {
                  onCloseMore();
                  onRestart();
                }}
                data-testid="ios-more-restart"
              >
                <span {...stylex.props(styles.grow)}>{labels.restart}</span>
              </Button>
              <div {...stylex.props(styles.menuDivider)} role="separator" />
              <Button
                size="sm"
                variant="ghost"
                role="menuitem"
                xstyle={[styles.menuItem, styles.menuItemDanger]}
                leading={<PowerIcon size={15} />}
                disabled={powerBusy}
                onClick={() => {
                  onCloseMore();
                  onShutdown();
                }}
                data-testid="ios-more-shutdown"
              >
                <span {...stylex.props(styles.grow)}>{labels.shutdown}</span>
              </Button>
            </div>
          </>
        ) : null}
      </span>
    </div>
  );
}
