import { useMemo } from "react";
import { Button, EmptyState } from "@soiadeck/ui-system-ts";
import * as stylex from "@stylexjs/stylex";
import { usePluginMessages } from "../../i18n";
import { iosSimStyles as styles } from "./iossim.stylex";
import { SimAnnotationSendBar } from "./SimAnnotationOverlay";
import { SimCtlBar } from "./SimCtlBar";
import { SimDeviceFrame } from "./SimDeviceFrame";
import { SimPhoneOutlineIcon, WarnIcon } from "./SimIcons";
import { SimToolbar } from "./SimToolbar";
import { SimTopBar } from "./SimTopBar";
import type { ComposerAttachCallback } from "./use-ios-sim";
import { useIosSim } from "./use-ios-sim";

export interface IosSimPaneProps {
  readonly sessionId: string;
  readonly sessionTitle?: string;
  readonly onAttachToComposer?: ComposerAttachCallback;
  readonly onOpenSession?: (sessionId: string) => void;
}

export function IosSimPane({
  sessionId,
  sessionTitle,
  onAttachToComposer,
  onOpenSession,
}: IosSimPaneProps) {
  const { t } = usePluginMessages();

  const toastMessages = useMemo(
    () => ({
      recheck: t("ios-simulator.toast.recheck"),
      reconnect: t("ios-simulator.toast.reconnect"),
      booting: t("ios-simulator.toast.booting"),
      home: t("ios-simulator.toast.home"),
      screenshot: t("ios-simulator.toast.screenshot"),
      recordStart: t("ios-simulator.toast.record_start"),
      recordStop: t("ios-simulator.toast.record_stop"),
      markSent: t("ios-simulator.toast.mark_sent"),
      attachFailed: t("ios-simulator.toast.attach_failed"),
      lock: t("ios-simulator.toast.lock"),
      appearanceDark: t("ios-simulator.toast.appearance_dark"),
      appearanceLight: t("ios-simulator.toast.appearance_light"),
      shutdown: t("ios-simulator.toast.shutdown"),
      takeover: t("ios-simulator.toast.takeover"),
      handback: t("ios-simulator.toast.handback"),
      cancelWait: t("ios-simulator.toast.cancel_wait"),
      actionFailed: t("ios-simulator.error.action_failed"),
      captureFailed: t("ios-simulator.error.capture_failed"),
    }),
    [t],
  );

  const sim = useIosSim({
    sessionId,
    sessionTitle,
    onAttachToComposer,
    onOpenSession,
    toastMessages,
  });

  const { paneState, sessionState, devices } = sim;
  const activeDevice = devices.find((item) => item.udid === sessionState.device_udid) ?? null;
  const deviceName = sessionState.device_name ?? activeDevice?.name ?? null;
  const deviceVersion = sessionState.os_version ?? activeDevice?.os_version ?? null;
  const ownerTitle =
    sessionState.busy_owner?.session_title || t("ios-simulator.state.unknown_owner");
  const live = paneState === "ok";
  const blocked =
    sessionState.control_state === "agent_active" ||
    sessionState.control_state === "awaiting_human";
  const isScrollable = sim.zoom === "100" || sim.zoom === "150";

  const topBar = (
    <SimTopBar
      paneState={paneState}
      loading={sim.initialLoading}
      sessionId={sessionId}
      devices={devices}
      activeUdid={sessionState.device_udid}
      activeName={deviceName}
      activeVersion={deviceVersion}
      zoom={sim.zoom}
      menuOpen={sim.menuOpen}
      labels={{
        toolbarLabel: t("ios-simulator.pane.label"),
        selectLabel: t("ios-simulator.device.select_label"),
        menuLabel: t("ios-simulator.device.menu_label"),
        noDevice: t("ios-simulator.device.no_device"),
        statusOn: t("ios-simulator.device.on"),
        statusOff: t("ios-simulator.device.off"),
        statusBusy: t("ios-simulator.device.busy"),
        zoomOut: t("ios-simulator.zoom.out"),
        zoomFit: t("ios-simulator.zoom.fit"),
        zoomFitTitle: t("ios-simulator.zoom.fit_title"),
        zoomActual: t("ios-simulator.zoom.actual"),
        zoomActualTitle: t("ios-simulator.zoom.actual_title"),
        zoomIn: t("ios-simulator.zoom.in"),
      }}
      onToggleMenu={() => {
        sim.setMoreOpen(false);
        sim.setMenuOpen((open) => !open);
      }}
      onCloseMenu={() => sim.setMenuOpen(false)}
      onSelectDevice={(udid) => {
        void sim.selectDevice(udid);
      }}
      onZoomChange={sim.setZoom}
    />
  );

  let body;
  if (paneState === "noxcode") {
    body = (
      <div {...stylex.props(styles.emptyWrap)} data-testid="ios-state-noxcode">
        <EmptyState
          icon={<WarnIcon size={22} />}
          title={t("ios-simulator.state.noxcode.title")}
          description={t("ios-simulator.state.noxcode.body")}
          actions={
            <Button
              size="sm"
              variant="secondary"
              label={t("ios-simulator.state.noxcode.action")}
              onClick={sim.recheck}
            />
          }
        />
      </div>
    );
  } else if (paneState === "nosim") {
    body = (
      <div {...stylex.props(styles.emptyWrap)} data-testid="ios-state-nosim">
        <EmptyState
          icon={<SimPhoneOutlineIcon size={22} />}
          title={t("ios-simulator.state.nosim.title")}
          description={t("ios-simulator.state.nosim.body")}
          actions={
            <Button
              size="sm"
              variant="secondary"
              label={t("ios-simulator.state.nosim.action")}
              onClick={sim.recheck}
            />
          }
        />
      </div>
    );
  } else if (paneState === "fail") {
    body = (
      <div {...stylex.props(styles.emptyWrap)} data-testid="ios-state-fail">
        <EmptyState
          icon={<WarnIcon size={22} />}
          title={t("ios-simulator.state.fail.title")}
          description={t("ios-simulator.state.fail.body")}
          actions={
            <Button
              size="sm"
              variant="secondary"
              label={t("ios-simulator.state.fail.action")}
              onClick={sim.recheck}
            />
          }
        />
      </div>
    );
  } else {
    body = (
      <div
        {...stylex.props(
          styles.stage,
          isScrollable && styles.stageScrollable,
          live && sim.mode === "mark" && styles.stageMarking,
        )}
      >
        <SimDeviceFrame
          paneState={paneState}
          deviceFamily={sessionState.device_family}
          orientation={sessionState.orientation}
          appearance={sessionState.appearance}
          zoom={sim.zoom}
          controlState={sessionState.control_state}
          mode={sim.mode}
          frame={sim.frame}
          hintVisible={sim.hintVisible}
          annotations={sim.annotations}
          annotationNote={sim.annotationNote}
          labels={{
            screenLabel: t("ios-simulator.screen.label"),
            waitingFrame: t("ios-simulator.screen.waiting_frame"),
            loadingBody: t("ios-simulator.state.loading.body"),
            bootTitle: t("ios-simulator.state.boot.title", {
              device: deviceName ?? t("ios-simulator.device.no_device"),
            }),
            bootBody: t("ios-simulator.state.boot.body"),
            lostTitle: t("ios-simulator.state.lost.title"),
            lostBody: t("ios-simulator.state.lost.body"),
            lostAction: t("ios-simulator.state.lost.action"),
            busyTitle: t("ios-simulator.state.busy.title"),
            busyBody: t("ios-simulator.state.busy.body", { owner: ownerTitle }),
            busySwitch: t("ios-simulator.state.busy.switch"),
            busyOpenOwner: t("ios-simulator.state.busy.open_owner"),
            offTitle: t("ios-simulator.state.off.title", {
              device: deviceName ?? t("ios-simulator.device.no_device"),
            }),
            offAction: t("ios-simulator.state.off.action"),
            ctlHint: t("ios-simulator.ctl.click_hint"),
          }}
          onInput={(payload) => {
            void sim.sendInput(payload);
          }}
          onBlockedClick={() => sim.setHintVisible(true)}
          onDismissHint={() => sim.setHintVisible(false)}
          onReconnect={() => {
            void sim.reconnectStream();
          }}
          onSwitchDevice={() => {
            sim.setMoreOpen(false);
            sim.setMenuOpen(true);
          }}
          onOpenOwner={sim.openOwner}
          onBoot={() => {
            void sim.bootDevice();
          }}
          onAddAnnotation={sim.addAnnotation}
        />

        {live && sim.mode === "mark" ? (
          <SimAnnotationSendBar
            count={sim.annotations.length}
            note={sim.annotationNote}
            sending={sim.sendingAnnotation}
            labels={{
              countText: t("ios-simulator.mark.count", { count: sim.annotations.length }),
              hintText: t("ios-simulator.mark.hint"),
              noteLabel: t("ios-simulator.mark.note_label"),
              notePlaceholder: t("ios-simulator.mark.note_placeholder"),
              undo: t("ios-simulator.mark.undo"),
              clear: t("ios-simulator.mark.clear"),
              cancel: t("ios-simulator.mark.cancel"),
              send: t("ios-simulator.mark.send"),
            }}
            onNoteChange={sim.setAnnotationNote}
            onUndo={sim.undoAnnotation}
            onClear={sim.clearAnnotations}
            onCancel={sim.cancelAnnotation}
            onSend={() => {
              void sim.sendAnnotation();
            }}
          />
        ) : null}

        {live || paneState === "lost" ? (
          <SimToolbar
            orientation={sessionState.orientation}
            appearance={sessionState.appearance}
            recording={sessionState.recording}
            mode={sim.mode}
            blocked={blocked}
            moreOpen={sim.moreOpen}
            labels={{
              toolbarLabel: t("ios-simulator.toolbar.label"),
              home: t("ios-simulator.tool.home"),
              rotate: t("ios-simulator.tool.rotate"),
              screenshot: t("ios-simulator.tool.screenshot"),
              record: t("ios-simulator.tool.record"),
              recordStop: t("ios-simulator.tool.record_stop"),
              point: t("ios-simulator.tool.point"),
              mark: t("ios-simulator.tool.mark"),
              more: t("ios-simulator.tool.more"),
              lock: t("ios-simulator.more.lock"),
              appearanceDark: t("ios-simulator.more.appearance_dark"),
              appearanceLight: t("ios-simulator.more.appearance_light"),
              shutdown: t("ios-simulator.more.shutdown"),
            }}
            onHome={() => {
              void sim.goHome();
            }}
            onRotate={() => {
              void sim.rotate();
            }}
            onScreenshot={() => {
              void sim.captureScreenshot();
            }}
            onToggleRecord={() => {
              void sim.toggleRecord();
            }}
            onSetMode={sim.setMode}
            onToggleMore={() => {
              sim.setMenuOpen(false);
              sim.setMoreOpen((open) => !open);
            }}
            onCloseMore={() => sim.setMoreOpen(false)}
            onLock={() => {
              void sim.lockScreen();
            }}
            onToggleAppearance={() => {
              void sim.toggleAppearance();
            }}
            onShutdown={() => {
              void sim.shutdownDevice();
            }}
          />
        ) : null}
      </div>
    );
  }

  return (
    <div {...stylex.props(styles.pane)} data-testid="ios-sim-pane">
      {topBar}
      {body}
      {live ? (
        <SimCtlBar
          controlState={sessionState.control_state}
          agentAction={sessionState.agent_action}
          controlReason={sessionState.control_reason}
          tips={{
            agent: t("ios-simulator.ctl.agent_tip"),
            awaiting: t("ios-simulator.ctl.awaiting_tip"),
            take: t("ios-simulator.ctl.takeover_tip"),
          }}
          labels={{
            agent: t("ios-simulator.ctl.agent"),
            awaiting: t("ios-simulator.ctl.awaiting"),
            takeoverBar: t("ios-simulator.ctl.takeover_bar"),
            takeover: t("ios-simulator.ctl.takeover"),
            handback: t("ios-simulator.ctl.handback"),
            cancelWait: t("ios-simulator.ctl.cancel_wait"),
          }}
          onTakeover={() => {
            void sim.takeover();
          }}
          onHandback={() => {
            void sim.handback();
          }}
          onCancelWait={() => {
            void sim.cancelWait();
          }}
        />
      ) : null}
      {sim.toast ? (
        <div
          key={sim.toast.id}
          role="status"
          {...stylex.props(styles.toast, sim.toast.tone === "warn" && styles.toastWarn)}
          data-testid="ios-toast"
        >
          {sim.toast.text}
        </div>
      ) : null}
    </div>
  );
}
