import { useEffect } from "react";
import { Badge, Button, IconButton, Spinner, StatusDot } from "@soiadeck/ui-system-ts";
import * as stylex from "@stylexjs/stylex";
import { iosSimStyles as styles } from "./iossim.stylex";
import type { SimDisplayStatus } from "./sim-lifecycle";
import { CheckIcon, ChevronDownIcon, RefreshIcon } from "./SimIcons";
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
  readonly refreshLabel: string;
  readonly badgeText: string;
  readonly zoomOut: string;
  readonly zoomFit: string;
  readonly zoomFitTitle: string;
  readonly zoomActual: string;
  readonly zoomActualTitle: string;
  readonly zoomIn: string;
}

export interface SimTopBarProps {
  readonly paneState: PaneState;
  readonly displayStatus: SimDisplayStatus;
  readonly loading?: boolean;
  readonly refreshing?: boolean;
  readonly powerBusy?: boolean;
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
  readonly onRefresh: () => void;
  readonly onZoomChange: (zoom: ZoomLevel) => void;
}

function isTransitionStatus(status: SimDisplayStatus): boolean {
  return (
    status === "loading" ||
    status === "booting" ||
    status === "shutting_down" ||
    status === "restarting" ||
    status === "refreshing" ||
    status === "reconnecting" ||
    status === "capturing" ||
    status === "recording_starting" ||
    status === "recording_stopping"
  );
}

function badgeVariant(status: SimDisplayStatus): "neutral" | "blue" | "orange" | "red" | "green" {
  if (status === "running") return "green";
  if (status === "recording" || status === "fail" || status === "noxcode") return "red";
  if (status === "busy" || status === "lost" || status === "nosim") return "orange";
  if (isTransitionStatus(status)) return "blue";
  return "neutral";
}

function dotVariant(status: SimDisplayStatus): "success" | "warning" | "error" | "neutral" {
  if (status === "running") return "success";
  if (status === "recording" || status === "fail" || status === "noxcode") return "error";
  if (status === "busy" || status === "lost" || status === "nosim" || isTransitionStatus(status)) return "warning";
  return "neutral";
}

export function SimTopBar({
  paneState,
  displayStatus,
  loading = false,
  refreshing = false,
  powerBusy = false,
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
  onRefresh,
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
    emptyList || paneState === "fail" || loading || powerBusy || devices.length === 0;
  const displayName = emptyList ? labels.noDevice : (activeName ?? labels.noDevice);
  const displayVersion = emptyList ? null : activeVersion;
  const zi = Math.max(0, ZOOM_LEVELS.indexOf(zoom));
  const transitioning = isTransitionStatus(displayStatus);

  return (
    <div {...stylex.props(styles.topBar)} role="toolbar" aria-label={labels.toolbarLabel}>
      <span {...stylex.props(styles.menuWrap)}>
        <Button
          size="sm"
          variant="ghost"
          xstyle={[styles.deviceButton, menuOpen && styles.deviceButtonActive]}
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
        </Button>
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
                  <Button
                    key={device.udid}
                    size="sm"
                    variant="ghost"
                    role="menuitemradio"
                    aria-checked={selected}
                    xstyle={styles.menuItem}
                    disabled={powerBusy}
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
                  </Button>
                );
              })}
            </div>
          </>
        ) : null}
      </span>

      <span {...stylex.props(styles.statusGroup)} data-testid="ios-status-badge" role="status" aria-live="polite">
        {transitioning ? (
          <Spinner size="sm" aria-hidden="true" />
        ) : (
          <StatusDot variant={dotVariant(displayStatus)} label={labels.badgeText} />
        )}
        <Badge label={labels.badgeText} variant={badgeVariant(displayStatus)} />
      </span>

      <span {...stylex.props(styles.grow)} />

      <IconButton
        size="sm"
        variant="ghost"
        xstyle={styles.zoomButton}
        label={labels.refreshLabel}
        icon={<RefreshIcon size={14} />}
        pending={refreshing}
        disabled={refreshing || powerBusy}
        onClick={onRefresh}
        data-testid="ios-refresh-button"
      />
      <Button
        size="xs"
        variant="ghost"
        xstyle={styles.zoomButton}
        title={labels.zoomOut}
        aria-label={labels.zoomOut}
        disabled={!live || zi <= 1}
        onClick={() => onZoomChange(ZOOM_LEVELS[Math.max(1, zi - 1)]!)}
        label="−"
      />
      <Button
        size="xs"
        variant="ghost"
        xstyle={[
          styles.zoomButton,
          styles.zoomButtonWide,
          zoom === "fit" && styles.zoomButtonActive,
        ]}
        title={labels.zoomFitTitle}
        aria-label={labels.zoomFitTitle}
        disabled={!live}
        onClick={() => onZoomChange("fit")}
        label={labels.zoomFit}
      />
      <Button
        size="xs"
        variant="ghost"
        xstyle={[
          styles.zoomButton,
          styles.zoomButtonWide,
          zoom === "100" && styles.zoomButtonActive,
        ]}
        title={labels.zoomActualTitle}
        aria-label={labels.zoomActualTitle}
        disabled={!live}
        onClick={() => onZoomChange("100")}
        label={labels.zoomActual}
      />
      <Button
        size="xs"
        variant="ghost"
        xstyle={styles.zoomButton}
        title={labels.zoomIn}
        aria-label={labels.zoomIn}
        disabled={!live || zi === ZOOM_LEVELS.length - 1}
        onClick={() => onZoomChange(ZOOM_LEVELS[Math.min(ZOOM_LEVELS.length - 1, zi === 0 ? 3 : zi + 1)]!)}
        label="+"
      />
    </div>
  );
}
