import { useEffect } from "react";
import * as stylex from "@stylexjs/stylex";
import { iosSimStyles as styles } from "./iossim.stylex";
import { CheckIcon, ChevronDownIcon } from "./SimIcons";
import type { PaneState, SimulatorDevice, ZoomLevel } from "./types";

export const ZOOM_LEVELS: readonly ZoomLevel[] = ["fit", "50", "75", "100", "150"];

export interface SimTopBarLabels {
  readonly toolbarLabel: string;
  readonly selectLabel: string;
  readonly menuLabel: string;
  readonly noDevice: string;
  readonly statusOn: string;
  readonly statusOff: string;
  readonly statusBusy: string;
  readonly zoomOut: string;
  readonly zoomFit: string;
  readonly zoomFitTitle: string;
  readonly zoomActual: string;
  readonly zoomActualTitle: string;
  readonly zoomIn: string;
}

export interface SimTopBarProps {
  readonly paneState: PaneState;
  readonly loading?: boolean;
  readonly sessionId: string;
  readonly devices: readonly SimulatorDevice[];
  readonly activeUdid: string | null;
  readonly activeName: string | null;
  readonly activeVersion: string | null;
  readonly zoom: ZoomLevel;
  readonly menuOpen: boolean;
  readonly labels: SimTopBarLabels;
  readonly onToggleMenu: () => void;
  readonly onCloseMenu: () => void;
  readonly onSelectDevice: (udid: string) => void;
  readonly onZoomChange: (zoom: ZoomLevel) => void;
}

export function SimTopBar({
  paneState,
  loading = false,
  sessionId,
  devices,
  activeUdid,
  activeName,
  activeVersion,
  zoom,
  menuOpen,
  labels,
  onToggleMenu,
  onCloseMenu,
  onSelectDevice,
  onZoomChange,
}: SimTopBarProps) {
  useEffect(() => {
    if (!menuOpen) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseMenu();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [menuOpen, onCloseMenu]);

  const live = paneState === "ok";
  const emptyList = paneState === "noxcode" || paneState === "nosim";
  const selectorDisabled =
    emptyList || paneState === "fail" || loading || devices.length === 0;
  const displayName = emptyList ? labels.noDevice : (activeName ?? labels.noDevice);
  const displayVersion = emptyList ? null : activeVersion;
  const zi = Math.max(0, ZOOM_LEVELS.indexOf(zoom));

  return (
    <div {...stylex.props(styles.topBar)} role="toolbar" aria-label={labels.toolbarLabel}>
      <span {...stylex.props(styles.menuWrap)}>
        <button
          type="button"
          {...stylex.props(styles.deviceButton, menuOpen && styles.deviceButtonActive)}
          aria-expanded={menuOpen}
          aria-haspopup="menu"
          aria-label={labels.selectLabel}
          disabled={selectorDisabled}
          onClick={onToggleMenu}
          data-testid="ios-device-select"
        >
          <span {...stylex.props(styles.deviceName)}>{displayName}</span>
          {displayVersion ? <span {...stylex.props(styles.deviceVersion)}>{displayVersion}</span> : null}
          <ChevronDownIcon size={12} />
        </button>
        {menuOpen ? (
          <>
            <span {...stylex.props(styles.scrim)} onClick={onCloseMenu} aria-hidden="true" />
            <div {...stylex.props(styles.menu)} role="menu" aria-label={labels.menuLabel} data-testid="ios-device-menu">
              {devices.map((device) => {
                const selected = device.udid === activeUdid;
                const busyByOther =
                  device.owner_session_id !== null && device.owner_session_id !== sessionId;
                const isBooted = device.state === "Booted" || device.state === "Booting";
                const statusText = busyByOther
                  ? labels.statusBusy
                  : isBooted
                    ? labels.statusOn
                    : labels.statusOff;
                return (
                  <button
                    key={device.udid}
                    type="button"
                    role="menuitemradio"
                    aria-checked={selected}
                    {...stylex.props(styles.menuItem)}
                    onClick={() => {
                      onCloseMenu();
                      onSelectDevice(device.udid);
                    }}
                  >
                    <span {...stylex.props(styles.menuCheck)}>
                      {selected ? <CheckIcon size={14} /> : null}
                    </span>
                    <span {...stylex.props(styles.grow, styles.ellipsis)}>
                      <span>{device.name}</span>
                      <span {...stylex.props(styles.menuVersion)}>{device.os_version}</span>
                    </span>
                    <span
                      {...stylex.props(
                        styles.menuStatus,
                        busyByOther ? styles.menuStatusBusy : isBooted ? styles.menuStatusOn : null,
                      )}
                    >
                      {statusText}
                    </span>
                  </button>
                );
              })}
            </div>
          </>
        ) : null}
      </span>
      <span {...stylex.props(styles.grow)} />
      <button
        type="button"
        {...stylex.props(styles.zoomButton)}
        title={labels.zoomOut}
        aria-label={labels.zoomOut}
        disabled={!live || zi <= 1}
        onClick={() => onZoomChange(ZOOM_LEVELS[Math.max(1, zi - 1)]!)}
      >
        −
      </button>
      <button
        type="button"
        {...stylex.props(
          styles.zoomButton,
          styles.zoomButtonWide,
          zoom === "fit" && styles.zoomButtonActive,
        )}
        title={labels.zoomFitTitle}
        aria-label={labels.zoomFitTitle}
        disabled={!live}
        onClick={() => onZoomChange("fit")}
      >
        {labels.zoomFit}
      </button>
      <button
        type="button"
        {...stylex.props(
          styles.zoomButton,
          styles.zoomButtonWide,
          zoom === "100" && styles.zoomButtonActive,
        )}
        title={labels.zoomActualTitle}
        aria-label={labels.zoomActualTitle}
        disabled={!live}
        onClick={() => onZoomChange("100")}
      >
        {labels.zoomActual}
      </button>
      <button
        type="button"
        {...stylex.props(styles.zoomButton)}
        title={labels.zoomIn}
        aria-label={labels.zoomIn}
        disabled={!live || zi === ZOOM_LEVELS.length - 1}
        onClick={() => onZoomChange(ZOOM_LEVELS[Math.min(ZOOM_LEVELS.length - 1, zi === 0 ? 3 : zi + 1)]!)}
      >
        +
      </button>
    </div>
  );
}
