import * as stylex from "@stylexjs/stylex";
import {
  borderVars,
  colorVars,
  focusVars,
  fontWeightVars,
  localColorVars,
  localRadiusVars,
  localSpacingVars,
  radiusVars,
  shadowVars,
  spacingVars,
  textSizeVars,
} from "@soiadeck/ui-system-ts/tokens.stylex";

export const iosSimStyles = stylex.create({
  pane: {
    flex: "1 1 0",
    minHeight: 0,
    minWidth: 0,
    width: "100%",
    height: "100%",
    display: "flex",
    flexDirection: "column",
    position: "relative",
    overflow: "hidden",
    containerType: "inline-size",
    backgroundColor: colorVars["--color-background-body"],
    color: colorVars["--color-text-primary"],
  },

  topBar: {
    flex: "none",
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1"],
    minHeight: 40,
    paddingBlock: spacingVars["--spacing-1-5"],
    paddingInline: spacingVars["--spacing-2"],
    borderBlockEndWidth: borderVars["--border-width"],
    borderBlockEndStyle: "solid",
    borderBlockEndColor: localColorVars["--line-2"],
    backgroundColor: colorVars["--color-background-surface"],
    boxSizing: "border-box",
  },

  grow: {
    flex: "1 1 0",
    minWidth: 0,
  },

  ellipsis: {
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
    minWidth: 0,
  },

  menuWrap: {
    position: "relative",
    display: "inline-flex",
    minWidth: 0,
    flexShrink: 1,
  },

  deviceButton: {
    appearance: "none",
    borderWidth: 0,
    backgroundColor: {
      default: "transparent",
      ":hover:not(:disabled)": colorVars["--color-overlay-hover"],
    },
    color: {
      default: colorVars["--color-text-primary"],
      ":disabled": colorVars["--color-text-disabled"],
    },
    cursor: {
      default: "pointer",
      ":disabled": "default",
    },
    display: "inline-flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    height: 28,
    maxWidth: "100%",
    minWidth: 0,
    paddingBlock: 0,
    paddingInline: spacingVars["--spacing-2"],
    borderRadius: localRadiusVars["--radius-pill-sm"],
    fontSize: textSizeVars["--font-size-base"],
    fontFamily: "inherit",
    boxSizing: "border-box",
    ":focus-visible": {
      outlineStyle: focusVars["--focus-outline-style"],
      outlineWidth: focusVars["--focus-outline-width"],
      outlineColor: focusVars["--focus-outline-color"],
      outlineOffset: -2,
    },
  },

  deviceButtonActive: {
    backgroundColor: colorVars["--color-overlay-hover"],
  },

  deviceName: {
    fontWeight: fontWeightVars["--font-weight-semibold"],
    minWidth: 0,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },

  deviceVersion: {
    color: colorVars["--color-text-secondary"],
    fontSize: textSizeVars["--font-size-xs"],
    whiteSpace: "nowrap",
    flexShrink: 0,
  },

  zoomButton: {
    appearance: "none",
    borderWidth: 0,
    backgroundColor: {
      default: "transparent",
      ":hover:not(:disabled)": colorVars["--color-overlay-hover"],
    },
    color: {
      default: colorVars["--color-text-secondary"],
      ":disabled": colorVars["--color-text-disabled"],
    },
    opacity: {
      default: 1,
      ":disabled": 0.45,
    },
    cursor: {
      default: "pointer",
      ":disabled": "default",
    },
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    height: 26,
    minWidth: 26,
    paddingInline: spacingVars["--spacing-1"],
    borderRadius: localRadiusVars["--radius-pill-sm"],
    fontSize: textSizeVars["--font-size-base"],
    lineHeight: 1,
    fontFamily: "inherit",
    flexShrink: 0,
    ":focus-visible": {
      outlineStyle: focusVars["--focus-outline-style"],
      outlineWidth: focusVars["--focus-outline-width"],
      outlineColor: focusVars["--focus-outline-color"],
      outlineOffset: -2,
    },
  },

  zoomButtonWide: {
    minWidth: "auto",
    paddingInline: spacingVars["--spacing-2"],
    fontSize: textSizeVars["--font-size-xs"],
  },

  zoomButtonActive: {
    backgroundColor: colorVars["--color-overlay-hover"],
    color: colorVars["--color-text-primary"],
    fontWeight: fontWeightVars["--font-weight-medium"],
  },

  scrim: {
    position: "fixed",
    inset: 0,
    zIndex: 60,
    backgroundColor: "transparent",
  },

  menu: {
    position: "absolute",
    zIndex: 70,
    left: 0,
    top: 32,
    minWidth: 260,
    maxWidth: "calc(100cqw - 16px)",
    maxHeight: 320,
    overflowY: "auto",
    padding: spacingVars["--spacing-1"],
    borderRadius: localRadiusVars["--radius-box"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    backgroundColor: colorVars["--color-background-popover"],
    boxShadow: shadowVars["--shadow-med"],
    display: "flex",
    flexDirection: "column",
    gap: 1,
    boxSizing: "border-box",
  },

  menuUp: {
    top: "auto",
    bottom: 36,
    left: "auto",
    right: 0,
    minWidth: 184,
  },

  menuItem: {
    appearance: "none",
    borderWidth: 0,
    backgroundColor: {
      default: "transparent",
      ":hover:not(:disabled)": colorVars["--color-overlay-hover"],
    },
    color: {
      default: colorVars["--color-text-primary"],
      ":disabled": colorVars["--color-text-disabled"],
    },
    cursor: {
      default: "pointer",
      ":disabled": "default",
    },
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    width: "100%",
    minHeight: 32,
    paddingBlock: spacingVars["--spacing-1-5"],
    paddingInline: spacingVars["--spacing-2"],
    borderRadius: localRadiusVars["--radius-pill-sm"],
    fontSize: textSizeVars["--font-size-base"],
    fontFamily: "inherit",
    textAlign: "start",
    boxSizing: "border-box",
    ":focus-visible": {
      outlineStyle: focusVars["--focus-outline-style"],
      outlineWidth: focusVars["--focus-outline-width"],
      outlineColor: focusVars["--focus-outline-color"],
      outlineOffset: -2,
    },
  },

  menuItemDanger: {
    color: {
      default: colorVars["--color-text-error"],
      ":disabled": colorVars["--color-text-disabled"],
    },
  },

  menuDivider: {
    height: 1,
    marginBlock: spacingVars["--spacing-1"],
    marginInline: spacingVars["--spacing-1-5"],
    backgroundColor: localColorVars["--line-2"],
    flexShrink: 0,
  },

  menuCheck: {
    flex: "none",
    width: 16,
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    color: colorVars["--color-text-accent"],
  },

  menuVersion: {
    color: colorVars["--color-text-secondary"],
    fontSize: textSizeVars["--font-size-xs"],
    marginInlineStart: spacingVars["--spacing-2"],
    whiteSpace: "nowrap",
  },

  menuStatus: {
    flex: "none",
    fontSize: textSizeVars["--font-size-xs"],
    color: colorVars["--color-text-secondary"],
    whiteSpace: "nowrap",
  },

  menuStatusOn: {
    color: colorVars["--color-text-green"],
  },

  menuStatusBusy: {
    color: colorVars["--color-text-warning"],
  },

  emptyWrap: {
    flex: "1 1 0",
    minHeight: 0,
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    padding: spacingVars["--spacing-6"],
  },

  stage: {
    flex: "1 1 0",
    minHeight: 0,
    minWidth: 0,
    position: "relative",
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    justifyContent: "center",
    gap: localSpacingVars["--spacing-2-5"],
    paddingTop: localSpacingVars["--spacing-3-5"],
    paddingInline: spacingVars["--spacing-3"],
    paddingBottom: spacingVars["--spacing-3"],
    overflowX: "hidden",
    overflowY: "hidden",
    backgroundColor: localColorVars["--line-2"],
    boxSizing: "border-box",
  },

  stageScrollable: {
    overflowY: "auto",
    justifyContent: "flex-start",
  },

  stageMarking: {
    cursor: "crosshair",
  },

  frameViewport: {
    flex: "1 1 0",
    minHeight: 0,
    minWidth: 0,
    width: "100%",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
  },

  frameViewportScrollable: {
    flex: "0 0 auto",
    alignItems: "flex-start",
  },

  /* Hardware bezel stays dark across light and dark host themes. */
  deviceFrame: {
    position: "relative",
    flex: "0 1 auto",
    minHeight: 0,
    maxHeight: "100%",
    maxWidth: "100%",
    borderRadius: "clamp(18px, 9cqw, 44px)",
    padding: "clamp(4px, 1.6cqw, 9px)",
    backgroundColor: "rgb(17, 17, 17)",
    boxSizing: "border-box",
    boxShadow: "0 10px 30px -14px rgba(0, 0, 0, 0.5)",
    userSelect: "none",
    ":focus-visible": {
      outlineStyle: focusVars["--focus-outline-style"],
      outlineWidth: focusVars["--focus-outline-width"],
      outlineColor: focusVars["--focus-outline-color"],
      outlineOffset: 3,
    },
  },

  deviceFrameTakeover: {
    boxShadow: `0 0 0 2px ${colorVars["--color-accent"]}, 0 10px 30px -14px rgba(0, 0, 0, 0.5)`,
  },

  deviceFrameMarking: {
    cursor: "crosshair",
  },

  devicePortraitIphone: {
    aspectRatio: "393 / 852",
    height: "100%",
  },

  deviceLandscapeIphone: {
    aspectRatio: "852 / 393",
    width: "100%",
    height: "auto",
  },

  devicePortraitIpad: {
    aspectRatio: "744 / 1133",
    height: "100%",
  },

  deviceLandscapeIpad: {
    aspectRatio: "1133 / 744",
    width: "100%",
    height: "auto",
  },

  zoom50Portrait: {
    height: "50%",
    width: "auto",
  },

  zoom75Portrait: {
    height: "75%",
    width: "auto",
  },

  zoom100Portrait: {
    height: 852,
    maxHeight: "none",
    width: "auto",
  },

  zoom150Portrait: {
    height: 1278,
    maxHeight: "none",
    width: "auto",
  },

  zoom50Landscape: {
    width: "50%",
    height: "auto",
  },

  zoom75Landscape: {
    width: "75%",
    height: "auto",
  },

  zoom100Landscape: {
    width: 852,
    maxWidth: "100%",
    height: "auto",
  },

  zoom150Landscape: {
    width: "100%",
    maxWidth: "100%",
    height: "auto",
  },

  screen: {
    position: "relative",
    width: "100%",
    height: "100%",
    borderRadius: "clamp(14px, 7.4cqw, 36px)",
    backgroundColor: "rgb(245, 245, 247)",
    color: "rgb(17, 17, 17)",
    overflow: "hidden",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    touchAction: "none",
  },

  screenDark: {
    backgroundColor: "rgb(28, 28, 30)",
    color: "rgb(255, 255, 255)",
  },

  screenImage: {
    width: "100%",
    height: "100%",
    objectFit: "contain",
    display: "block",
    pointerEvents: "none",
    userSelect: "none",
  },

  screenWaiting: {
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    justifyContent: "center",
    gap: spacingVars["--spacing-2"],
    padding: spacingVars["--spacing-4"],
    fontSize: textSizeVars["--font-size-xs"],
    color: colorVars["--color-text-secondary"],
    textAlign: "center",
  },

  overlay: {
    position: "absolute",
    inset: 0,
    zIndex: 3,
    display: "flex",
    flexDirection: "column",
    alignItems: "center",
    justifyContent: "center",
    gap: spacingVars["--spacing-2"],
    padding: "10%",
    borderRadius: "inherit",
    backgroundColor: "rgba(17, 17, 17, 0.82)",
    color: "rgb(255, 255, 255)",
    textAlign: "center",
    fontSize: textSizeVars["--font-size-base"],
    boxSizing: "border-box",
  },

  overlayHint: {
    fontSize: textSizeVars["--font-size-xs"],
    opacity: 0.78,
    lineHeight: 1.5,
  },

  overlayActions: {
    display: "flex",
    gap: spacingVars["--spacing-2"],
    flexWrap: "wrap",
    justifyContent: "center",
    marginBlockStart: spacingVars["--spacing-1"],
  },

  annotationLayer: {
    position: "absolute",
    inset: 0,
    width: "100%",
    height: "100%",
    zIndex: 4,
    cursor: "crosshair",
    touchAction: "none",
  },

  annotationSvg: {
    position: "absolute",
    inset: 0,
    width: "100%",
    height: "100%",
    fill: "none",
    stroke: colorVars["--color-error"],
    strokeWidth: 2,
    pointerEvents: "none",
  },

  annotationNoteBadge: {
    position: "absolute",
    zIndex: 5,
    maxWidth: "82%",
    paddingBlock: 2,
    paddingInline: spacingVars["--spacing-2"],
    borderRadius: localRadiusVars["--radius-pill-sm"],
    backgroundColor: colorVars["--color-error"],
    color: colorVars["--color-on-error"],
    fontSize: textSizeVars["--font-size-xs"],
    lineHeight: 1.35,
    whiteSpace: "nowrap",
    overflow: "hidden",
    textOverflow: "ellipsis",
    pointerEvents: "none",
  },

  sendBar: {
    flex: "none",
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1-5"],
    width: "100%",
    maxWidth: 420,
    paddingBlock: spacingVars["--spacing-1-5"],
    paddingInline: spacingVars["--spacing-2"],
    borderRadius: localRadiusVars["--radius-box"],
    backgroundColor: colorVars["--color-background-card"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    fontSize: textSizeVars["--font-size-xs"],
    color: colorVars["--color-text-secondary"],
    boxSizing: "border-box",
    boxShadow: shadowVars["--shadow-low"],
  },

  sendBarRow: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    flexWrap: "wrap",
  },

  noteInput: {
    flex: "1 1 160px",
    minWidth: 0,
    height: 28,
    paddingBlock: 0,
    paddingInline: spacingVars["--spacing-2"],
    borderRadius: localRadiusVars["--radius-pill-sm"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    backgroundColor: colorVars["--color-background-body"],
    color: colorVars["--color-text-primary"],
    fontSize: textSizeVars["--font-size-xs"],
    fontFamily: "inherit",
    boxSizing: "border-box",
    ":focus-visible": {
      outlineStyle: focusVars["--focus-outline-style"],
      outlineWidth: focusVars["--focus-outline-width"],
      outlineColor: focusVars["--focus-outline-color"],
      outlineOffset: -1,
    },
  },

  toolbar: {
    flex: "none",
    maxWidth: "100%",
    display: "inline-flex",
    alignItems: "center",
    gap: 2,
    padding: 3,
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: colorVars["--color-background-card"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    boxShadow: shadowVars["--shadow-low"],
    boxSizing: "border-box",
  },

  toolButton: {
    appearance: "none",
    borderWidth: 0,
    backgroundColor: {
      default: "transparent",
      ":hover:not(:disabled)": colorVars["--color-overlay-hover"],
    },
    color: {
      default: colorVars["--color-text-secondary"],
      ":disabled": colorVars["--color-text-disabled"],
    },
    opacity: {
      default: 1,
      ":disabled": 0.35,
    },
    cursor: {
      default: "pointer",
      ":disabled": "default",
    },
    display: "inline-flex",
    alignItems: "center",
    justifyContent: "center",
    width: 30,
    height: 28,
    padding: 0,
    borderRadius: radiusVars["--radius-full"],
    flexShrink: 0,
    ":focus-visible": {
      outlineStyle: focusVars["--focus-outline-style"],
      outlineWidth: focusVars["--focus-outline-width"],
      outlineColor: focusVars["--focus-outline-color"],
      outlineOffset: -2,
    },
  },

  toolButtonActive: {
    backgroundColor: colorVars["--color-overlay-hover"],
    color: colorVars["--color-text-primary"],
  },

  toolButtonRecording: {
    backgroundColor: colorVars["--color-error-muted"],
    color: colorVars["--color-text-error"],
  },

  toolSeparator: {
    width: 1,
    height: 16,
    marginInline: 2,
    backgroundColor: localColorVars["--line-2"],
    flexShrink: 0,
  },

  ctlDock: {
    flex: "none",
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    paddingBlock: spacingVars["--spacing-1-5"],
    paddingInline: spacingVars["--spacing-2"],
    borderBlockStartWidth: borderVars["--border-width"],
    borderBlockStartStyle: "solid",
    borderBlockStartColor: localColorVars["--line-2"],
    backgroundColor: colorVars["--color-background-surface"],
    boxSizing: "border-box",
  },

  ctlPill: {
    display: "inline-flex",
    alignItems: "center",
    flexWrap: "wrap",
    justifyContent: "center",
    gap: spacingVars["--spacing-2"],
    paddingBlock: 4,
    paddingInline: spacingVars["--spacing-2"],
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: colorVars["--color-background-card"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    fontSize: textSizeVars["--font-size-xs"],
    color: colorVars["--color-text-secondary"],
    maxWidth: "100%",
    boxSizing: "border-box",
  },

  ctlPillWait: {
    borderColor: colorVars["--color-warning"],
    backgroundColor: colorVars["--color-warning-muted"],
    color: colorVars["--color-text-warning"],
  },

  ctlPillTake: {
    borderColor: colorVars["--color-accent"],
    backgroundColor: colorVars["--color-accent-muted"],
    color: colorVars["--color-text-accent"],
  },

  ctlStatus: {
    display: "inline-flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    paddingInlineStart: spacingVars["--spacing-1"],
    fontWeight: fontWeightVars["--font-weight-medium"],
    minWidth: 0,
  },

  ctlDot: {
    width: 7,
    height: 7,
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: colorVars["--color-accent"],
    flexShrink: 0,
  },

  ctlAction: {
    appearance: "none",
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    backgroundColor: {
      default: colorVars["--color-background-surface"],
      ":hover:not(:disabled)": colorVars["--color-overlay-hover"],
    },
    color: colorVars["--color-text-primary"],
    cursor: {
      default: "pointer",
      ":disabled": "default",
    },
    display: "inline-flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1"],
    height: 24,
    paddingBlock: 0,
    paddingInline: spacingVars["--spacing-2"],
    borderRadius: radiusVars["--radius-full"],
    fontSize: textSizeVars["--font-size-xs"],
    fontWeight: fontWeightVars["--font-weight-medium"],
    fontFamily: "inherit",
    whiteSpace: "nowrap",
    ":focus-visible": {
      outlineStyle: focusVars["--focus-outline-style"],
      outlineWidth: focusVars["--focus-outline-width"],
      outlineColor: focusVars["--focus-outline-color"],
      outlineOffset: -1,
    },
  },

  ctlActionPrimary: {
    borderColor: colorVars["--color-accent"],
    backgroundColor: colorVars["--color-accent"],
    color: colorVars["--color-on-accent"],
  },

  ctlHint: {
    position: "absolute",
    left: "50%",
    top: "50%",
    transform: "translate(-50%, -50%)",
    zIndex: 6,
    display: "inline-flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-3"],
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: "rgba(17, 17, 17, 0.88)",
    color: "rgb(255, 255, 255)",
    fontSize: textSizeVars["--font-size-xs"],
    fontWeight: fontWeightVars["--font-weight-medium"],
    whiteSpace: "nowrap",
    boxShadow: shadowVars["--shadow-med"],
    cursor: "pointer",
    borderWidth: 0,
    fontFamily: "inherit",
  },

  toast: {
    position: "absolute",
    left: "50%",
    bottom: 52,
    transform: "translateX(-50%)",
    zIndex: 80,
    maxWidth: "calc(100cqw - 24px)",
    paddingBlock: spacingVars["--spacing-1-5"],
    paddingInline: spacingVars["--spacing-3"],
    borderRadius: radiusVars["--radius-full"],
    backgroundColor: "rgba(17, 17, 17, 0.9)",
    color: "rgb(255, 255, 255)",
    fontSize: textSizeVars["--font-size-xs"],
    fontWeight: fontWeightVars["--font-weight-medium"],
    boxShadow: shadowVars["--shadow-med"],
    pointerEvents: "none",
    whiteSpace: "nowrap",
    overflow: "hidden",
    textOverflow: "ellipsis",
  },

  toastWarn: {
    backgroundColor: colorVars["--color-warning"],
    color: colorVars["--color-on-warning"],
  },

  annotationNoteBadgeAt: (left: string, top: string) => ({
    left,
    top,
  }),

  statusGroup: {
    display: "inline-flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    flexShrink: 0,
  },

  errorStrip: {
    flex: "none",
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    paddingBlock: spacingVars["--spacing-1-5"],
    paddingInline: spacingVars["--spacing-2"],
    borderBlockEndWidth: borderVars["--border-width"],
    borderBlockEndStyle: "solid",
    borderBlockEndColor: colorVars["--color-error"],
    backgroundColor: colorVars["--color-error-muted"],
    color: colorVars["--color-on-error-muted"],
    fontSize: textSizeVars["--font-size-xs"],
    boxSizing: "border-box",
  },

  errorStripText: {
    flex: "1 1 0",
    minWidth: 0,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },

  errorCodeText: {
    color: colorVars["--color-text-secondary"],
    fontSize: textSizeVars["--font-size-xs"],
    fontFamily: "monospace",
  },
});
