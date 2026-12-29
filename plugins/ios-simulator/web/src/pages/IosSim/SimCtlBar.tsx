import { Button } from "@soiadeck/ui-system-ts";
import * as stylex from "@stylexjs/stylex";
import { iosSimStyles as styles } from "./iossim.stylex";
import { HandIcon, LockIcon } from "./SimIcons";
import type { ControlState } from "./types";

export interface SimCtlBarTips {
  readonly agent: string;
  readonly awaiting: string;
  readonly take: string;
}

export interface SimCtlBarLabels {
  readonly agent: string;
  readonly awaiting: string;
  readonly takeoverBar: string;
  readonly takeover: string;
  readonly handback: string;
  readonly cancelWait: string;
}

export interface SimCtlBarProps {
  readonly controlState: ControlState;
  readonly agentAction?: string | null;
  readonly controlReason?: string | null;
  readonly busy?: boolean;
  readonly tips: SimCtlBarTips;
  readonly labels: SimCtlBarLabels;
  readonly onTakeover: () => void;
  readonly onHandback: () => void;
  readonly onCancelWait: () => void;
}

export function SimCtlBar({
  controlState,
  agentAction,
  controlReason,
  busy = false,
  tips,
  labels,
  onTakeover,
  onHandback,
  onCancelWait,
}: SimCtlBarProps) {
  if (controlState === "idle") return null;

  if (controlState === "agent_active") {
    const title = agentAction ? `${tips.agent}: ${agentAction}` : tips.agent;
    return (
      <div {...stylex.props(styles.ctlDock)}>
        <div {...stylex.props(styles.ctlPill)} role="status" data-testid="ios-ctl-agent">
          <span {...stylex.props(styles.ctlStatus)} title={title}>
            <span {...stylex.props(styles.ctlDot)} aria-hidden="true" />
            <span>{labels.agent}</span>
          </span>
          <Button
            size="xs"
            variant="secondary"
            xstyle={styles.ctlAction}
            leading={<HandIcon size={14} />}
            label={labels.takeover}
            disabled={busy}
            isLoading={busy}
            onClick={onTakeover}
          />
        </div>
      </div>
    );
  }

  if (controlState === "awaiting_human") {
    const title = controlReason ? `${tips.awaiting} (${controlReason})` : tips.awaiting;
    return (
      <div {...stylex.props(styles.ctlDock)}>
        <div {...stylex.props(styles.ctlPill, styles.ctlPillWait)} role="alert" data-testid="ios-ctl-awaiting">
          <span {...stylex.props(styles.ctlStatus)} title={title}>
            <LockIcon size={14} />
            <span>{labels.awaiting}</span>
          </span>
          <Button
            size="xs"
            variant="secondary"
            xstyle={styles.ctlAction}
            label={labels.cancelWait}
            disabled={busy}
            onClick={onCancelWait}
          />
          <Button
            size="xs"
            variant="primary"
            xstyle={[styles.ctlAction, styles.ctlActionPrimary]}
            leading={<HandIcon size={14} />}
            label={labels.takeover}
            disabled={busy}
            isLoading={busy}
            onClick={onTakeover}
          />
        </div>
      </div>
    );
  }

  return (
    <div {...stylex.props(styles.ctlDock)}>
      <div {...stylex.props(styles.ctlPill, styles.ctlPillTake)} role="status" data-testid="ios-ctl-takeover">
        <span {...stylex.props(styles.ctlStatus)} title={tips.take}>
          <HandIcon size={14} />
          <span>{labels.takeoverBar}</span>
        </span>
        <Button
          size="xs"
          variant="primary"
          xstyle={[styles.ctlAction, styles.ctlActionPrimary]}
          label={labels.handback}
          disabled={busy}
          isLoading={busy}
          onClick={onHandback}
        />
      </div>
    </div>
  );
}

export interface SimCtlHintProps {
  readonly label: string;
  readonly onClose: () => void;
}

export function SimCtlHint({ label, onClose }: SimCtlHintProps) {
  return (
    <Button
      size="xs"
      variant="ghost"
      xstyle={styles.ctlHint}
      role="status"
      leading={<HandIcon size={14} />}
      label={label}
      onClick={(event) => {
        event.stopPropagation();
        onClose();
      }}
      data-testid="ios-ctl-hint"
    />
  );
}
