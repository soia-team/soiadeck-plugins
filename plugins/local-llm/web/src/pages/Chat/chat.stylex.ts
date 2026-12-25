import * as stylex from "@stylexjs/stylex";
import {
  borderVars,
  colorVars,
  durationVars,
  localRadiusVars,
  localSpacingVars,
  radiusVars,
  spacingVars,
  surfaceVars,
} from "@soiadeck/ui-system-ts/tokens.stylex";

const caretBlink = stylex.keyframes({
  "50%": { opacity: 0 },
});

export const chatStyles = stylex.create({
  frame: {
    display: "grid",
    gridTemplateColumns: "228px minmax(0, 1fr)",
    height: "calc(100dvh - 176px)",
    minHeight: 420,
    minWidth: 0,
    overflow: "hidden",
    backgroundColor: colorVars["--color-background-surface"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
    "@media (max-width: 860px)": {
      gridTemplateColumns: "180px minmax(0, 1fr)",
    },
    "@media (max-width: 820px)": {
      gridTemplateColumns: "minmax(0, 1fr)",
      height: "calc(100dvh - 168px)",
      minHeight: 360,
    },
    "@media (max-width: 520px)": {
      height: "calc(100dvh - 196px)",
      minHeight: 320,
    },
  },

  sessionsRail: {
    display: "flex",
    flexDirection: "column",
    minWidth: 0,
    minHeight: 0,
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: localSpacingVars["--spacing-2-5"],
    borderInlineEndWidth: borderVars["--border-width"],
    borderInlineEndStyle: "solid",
    borderInlineEndColor: colorVars["--color-border"],
    "@media (max-width: 820px)": {
      display: "none",
    },
  },
  drawerBody: {
    display: "flex",
    flexDirection: "column",
    minWidth: 0,
    minHeight: 0,
    height: "100%",
    backgroundColor: surfaceVars["--surface-card-solid"],
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: localSpacingVars["--spacing-2-5"],
  },
  sessionsRailBody: {
    flexGrow: 1,
    minWidth: 0,
    minHeight: 0,
  },
  sessionsFootInner: {
    paddingBlockStart: spacingVars["--spacing-2"],
  },
  grow: {
    flexGrow: 1,
    minWidth: 0,
  },
  sessionsHead: {
    paddingInline: spacingVars["--spacing-1-5"],
    paddingBlockEnd: spacingVars["--spacing-1"],
  },
  sessionsNote: {
    paddingInline: spacingVars["--spacing-1-5"],
    paddingBlockEnd: localSpacingVars["--spacing-2-5"],
  },
  sessionsList: {
    flexGrow: 1,
    flexShrink: 1,
    flexBasis: 0,
    minHeight: 0,
    overflowY: "auto",
  },
  sessionsFoot: {
    marginBlockStart: spacingVars["--spacing-2"],
    paddingBlockStart: localSpacingVars["--spacing-2-5"],
    paddingInline: spacingVars["--spacing-1-5"],
  },

  mainPane: {
    display: "flex",
    flexDirection: "column",
    minWidth: 0,
    minHeight: 0,
    overflow: "hidden",
  },
  topbar: {
    flex: "none",
    minHeight: spacingVars["--spacing-12"],
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
    borderBlockEndWidth: borderVars["--border-width"],
    borderBlockEndStyle: "solid",
    borderBlockEndColor: colorVars["--color-border"],
    flexWrap: "wrap",
    rowGap: spacingVars["--spacing-1-5"],
    "@media (max-width: 640px)": {
      paddingInline: spacingVars["--spacing-3"],
    },
  },
  narrowOnly: {
    display: "none",
    "@media (max-width: 820px)": {
      display: "inline-flex",
    },
  },
  hideNarrow: {
    display: "block",
    "@media (max-width: 640px)": {
      display: "none",
    },
  },
  hideMedium: {
    display: "inline",
    marginInlineEnd: spacingVars["--spacing-2"],
    "@media (max-width: 1024px)": {
      display: "none",
    },
  },
  modelChip: {
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: localSpacingVars["--spacing-2-5"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-element"],
    maxWidth: "100%",
    minWidth: 0,
  },
  modelChipName: {
    maxWidth: 220,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
    "@media (max-width: 640px)": {
      maxWidth: 130,
    },
  },
  errorWrap: {
    paddingBlockStart: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-4"],
  },

  stream: {
    flexGrow: 1,
    flexShrink: 1,
    flexBasis: 0,
    minHeight: 0,
    overflowY: "auto",
    scrollBehavior: "smooth",
    paddingBlockStart: spacingVars["--spacing-6"],
    paddingBlockEnd: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-6"],
    "@media (max-width: 640px)": {
      paddingBlockStart: spacingVars["--spacing-4"],
      paddingInline: spacingVars["--spacing-3"],
    },
  },
  readingCol: {
    width: "100%",
    maxWidth: 760,
    marginInline: "auto",
    minWidth: 0,
  },
  emptyReady: {
    paddingBlockStart: spacingVars["--spacing-10"],
    paddingBlockEnd: spacingVars["--spacing-4"],
    textAlign: "center",
    marginInline: "auto",
    "@media (max-width: 640px)": {
      paddingBlockStart: spacingVars["--spacing-6"],
    },
  },
  emptyStopped: {
    marginBlock: "auto",
    marginInline: "auto",
  },
  presets: {
    marginBlockStart: spacingVars["--spacing-2"],
    justifyContent: "center",
  },

  userTurn: {
    alignSelf: "flex-end",
    maxWidth: "82%",
    minWidth: 0,
    "@media (max-width: 700px)": {
      maxWidth: "92%",
    },
  },
  userMeta: {
    textAlign: "end",
  },
  bubbleUser: {
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: localSpacingVars["--spacing-4-5"],
    borderRadius: localRadiusVars["--radius-chat-bubble"],
    backgroundColor: surfaceVars["--surface-session-soft"],
    wordBreak: "break-word",
  },
  assistantTurn: {
    alignSelf: "stretch",
    minWidth: 0,
  },
  assistantBody: {
    minWidth: 0,
    wordBreak: "break-word",
  },
  caret: {
    display: "inline-block",
    inlineSize: 2,
    blockSize: "1em",
    marginInlineStart: spacingVars["--spacing-0-5"],
    verticalAlign: "text-bottom",
    backgroundColor: colorVars["--color-accent"],
    animationName: caretBlink,
    animationDuration: durationVars["--duration-slow"],
    animationTimingFunction: "steps(2)",
    animationIterationCount: "infinite",
    "@media (prefers-reduced-motion: reduce)": {
      animationName: "none",
    },
  },
  msgActions: {
    minHeight: spacingVars["--spacing-7"],
  },

  think: {
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-3"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
    backgroundColor: colorVars["--color-background-body"],
  },
  thinkToggle: {
    display: "flex",
    alignItems: "center",
    width: "100%",
    paddingBlock: 0,
    paddingInline: 0,
    minHeight: 0,
    height: "auto",
    borderWidth: 0,
    borderStyle: "none",
    backgroundColor: "transparent",
    color: colorVars["--color-text-secondary"],
    textAlign: "start",
    "@media (hover: hover)": {
      ":hover:not(:disabled)": { color: colorVars["--color-text-accent"] },
    },
  },
  thinkRow: {
    width: "100%",
  },
  thinkKind: {
    color: colorVars["--color-text-purple"],
  },
  thinkCaret: {
    marginInlineStart: "auto",
  },
  thinkBody: {
    marginBlockStart: spacingVars["--spacing-1-5"],
  },
  thinkBodyClamped: {
    display: "-webkit-box",
    WebkitLineClamp: 3,
    WebkitBoxOrient: "vertical",
    overflow: "hidden",
  },
  thinkBodyOpen: {
    whiteSpace: "pre-wrap",
    maxHeight: 260,
    overflowY: "auto",
  },

  composerDock: {
    flex: "none",
    paddingBlockStart: spacingVars["--spacing-2"],
    paddingBlockEnd: spacingVars["--spacing-4"],
    paddingInline: spacingVars["--spacing-6"],
    "@media (max-width: 640px)": {
      paddingBlockEnd: spacingVars["--spacing-3"],
      paddingInline: spacingVars["--spacing-3"],
    },
  },
  composerCard: {
    width: "100%",
    maxWidth: 760,
    marginInline: "auto",
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: localSpacingVars["--spacing-3-5"],
    borderRadius: localRadiusVars["--radius-chat-composer"],
    backgroundColor: surfaceVars["--surface-session-soft"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
  },
  composerBar: {
    paddingBlockStart: spacingVars["--spacing-1"],
  },
  num: {
    fontVariantNumeric: "tabular-nums",
  },
  mono: {
    fontFamily: "var(--font-family-code)",
  },
});
