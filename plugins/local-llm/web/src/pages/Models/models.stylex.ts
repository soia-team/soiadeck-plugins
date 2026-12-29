import * as stylex from "@stylexjs/stylex";
import { colorVars, radiusVars, shadowVars, spacingVars, textSizeVars } from "@soiadeck/ui-system-ts/tokens.stylex";

const STEP_10 = `calc(${spacingVars["--spacing-2"]} + ${spacingVars["--spacing-0-5"]})`;
const STEP_14 = `calc(${spacingVars["--spacing-3"]} + ${spacingVars["--spacing-0-5"]})`;
const STEP_18 = `calc(${spacingVars["--spacing-4"]} + ${spacingVars["--spacing-0-5"]})`;

export const modelsStyles = stylex.create({
  head: {
    marginBlockEnd: {
      default: spacingVars["--spacing-4"],
      "@container main (max-width: 640px)": spacingVars["--spacing-3"],
    },
  },

  filters: {
    display: "flex",
    alignItems: "center",
    columnGap: spacingVars["--spacing-3"],
    rowGap: spacingVars["--spacing-3"],
    marginBlockEnd: STEP_14,
  },
  chipRow: {
    display: "flex",
    flexWrap: "wrap",
    gap: spacingVars["--spacing-1-5"],
    justifyContent: "flex-start",
    marginInlineStart: 0,
  },
  searchField: {
    flex: 1,
    minWidth: 0,
    maxWidth: 420,
    marginInlineStart: "auto",
    "@media (max-width: 700px)": {
      marginInlineStart: 0,
    },
  },

  list: {
    display: "flex",
    flexDirection: "column",
    gap: STEP_10,
    containerName: "llm-list",
    containerType: "inline-size",
  },
  headerRow: {
    display: "grid",
    gridTemplateColumns: "296px 100px 132px minmax(0, 1fr) 168px 206px",
    alignItems: "center",
    columnGap: STEP_18,
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: STEP_18,
    "@container llm-list (max-width: 1028px)": {
      display: "none",
    },
  },
  headerCol: {
    letterSpacing: "0.04em",
  },
  row: {
    position: "relative",
    display: "grid",
    gridTemplateColumns: "296px 100px 132px minmax(0, 1fr) 168px 206px",
    alignItems: "center",
    columnGap: STEP_18,
    rowGap: STEP_18,
    paddingBlock: spacingVars["--spacing-4"],
    paddingInline: STEP_18,
    backgroundImage: `linear-gradient(180deg, ${colorVars["--color-background-card"]}, ${colorVars["--color-background-surface"]})`,
    borderWidth: 1,
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-container"],
    boxShadow: shadowVars["--shadow-low"],
  },
  rowHover: {
    "@media (hover: hover)": {
      ":hover": { borderColor: colorVars["--color-border-emphasized"] },
    },
  },
  rowConfirm: {
    backgroundImage: "none",
    backgroundColor: colorVars["--color-background-red"],
    borderColor: `color-mix(in srgb, ${colorVars["--color-error"]} 36%, ${colorVars["--color-border"]})`,
  },
  rowBar: {
    "::before": {
      content: '""',
      position: "absolute",
      insetInlineStart: 0,
      insetBlockStart: STEP_14,
      insetBlockEnd: STEP_14,
      inlineSize: 3,
      borderStartStartRadius: 0,
      borderStartEndRadius: radiusVars["--radius-inner"],
      borderEndStartRadius: 0,
      borderEndEndRadius: radiusVars["--radius-inner"],
      backgroundColor: colorVars["--color-icon-disabled"],
    },
  },
  rowBarOn: {
    "::before": {
      backgroundColor: colorVars["--color-accent"],
    },
  },
  rowBarWarn: {
    "::before": {
      backgroundColor: colorVars["--color-warning"],
    },
  },
  rowBarError: {
    "::before": {
      backgroundColor: colorVars["--color-error"],
    },
  },

  rowMain: {
    minWidth: 0,
  },
  nameRow: {
    display: "flex",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    minWidth: 0,
  },
  nameButton: {
    overflow: "hidden",
    minWidth: 0,
    flex: "0 1 auto",
    letterSpacing: "-0.01em",
    overflowWrap: "anywhere",
    whiteSpace: "normal",
    textAlign: "start",
    "@media (hover: hover)": {
      ":hover": {
        textDecorationLine: "underline",
        textUnderlineOffset: 3,
      },
    },
  },

  nameText: {
    cursor: "pointer",
    "@media (hover: hover)": {
      ":hover": { color: colorVars["--color-text-accent"] },
    },
  },

  recommendedBadge: {
    flex: "none",
  },
  rowSub: {
    marginBlockStart: spacingVars["--spacing-0-5"],
  },
  mono: {
    fontFamily: "var(--font-family-code)",
  },

  cell: {
    minWidth: 0,
  },
  cellLabel: {
    letterSpacing: "0.05em",
  },
  cellValue: {
    marginBlockStart: spacingVars["--spacing-0-5"],
  },
  cellFit: {
    marginBlockStart: spacingVars["--spacing-1"],
  },

  note: {
    minWidth: 0,
  },
  num: {
    fontVariantNumeric: "tabular-nums",
    letterSpacing: "-0.02em",
  },
  noteBleed: {
    margin: 0,
  },

  state: {
    minWidth: 0,
  },
  statusBadge: {
    gap: spacingVars["--spacing-1-5"],
    paddingBlock: spacingVars["--spacing-1"],
    paddingInline: STEP_10,
  },

  actions: {
    display: "flex",
    alignItems: "center",
    flexWrap: "wrap",
    gap: spacingVars["--spacing-1"],
    justifyContent: "flex-end",
    minWidth: 0,
  },
  actionButton: {
    flexShrink: 0,
    whiteSpace: "nowrap",
  },
  errorHint: {
    marginBlockStart: spacingVars["--spacing-0-5"],
    overflowWrap: "anywhere",
  },
  confirmBar: {
    gridColumn: "1 / -1",
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    justifyContent: "space-between",
    columnGap: spacingVars["--spacing-3"],
    rowGap: spacingVars["--spacing-2"],
    minWidth: 0,
    paddingBlockStart: spacingVars["--spacing-2"],
    borderBlockStartWidth: 1,
    borderBlockStartStyle: "solid",
    borderBlockStartColor: `color-mix(in srgb, ${colorVars["--color-error"]} 24%, ${colorVars["--color-border"]})`,
  },
  confirmQuestion: {
    flex: "1 1 180px",
    minWidth: 0,
    overflowWrap: "break-word",
  },
  confirmActions: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    justifyContent: "flex-end",
    columnGap: spacingVars["--spacing-2"],
    rowGap: spacingVars["--spacing-1-5"],
    flexShrink: 0,
    marginInlineStart: "auto",
  },
  dangerTone: {
    borderColor: `color-mix(in srgb, ${colorVars["--color-error"]} 45%, ${colorVars["--color-border-emphasized"]})`,
  },
  empty: {
    paddingBlock: spacingVars["--spacing-10"],
    textAlign: "center",
  },
  emptyTitleScale: {
    "--text-heading-3-size": textSizeVars["--font-size-xl"],
    marginBlock: 0,
  },

  rowNarrow5: {
    "@container llm-list (min-width: 830.01px) and (max-width: 1028px)": {
      gridTemplateColumns: "minmax(0, 1fr) 92px 124px 156px 206px",
      columnGap: STEP_14,
      rowGap: STEP_14,
    },
  },
  rowNarrow3: {
    "@container llm-list (min-width: 472.01px) and (max-width: 830px)": {
      gridTemplateColumns: "minmax(0, 1fr) 92px 156px",
      columnGap: STEP_14,
      rowGap: spacingVars["--spacing-3"],
    },
  },
  rowNarrow1: {
    "@container llm-list (max-width: 472px)": {
      gridTemplateColumns: "minmax(0, 1fr)",
      columnGap: STEP_14,
      rowGap: spacingVars["--spacing-3"],
    },
  },
  noteHidden: {
    "@container llm-list (max-width: 1028px)": {
      display: "none",
    },
  },
  formatCellHidden: {
    "@container llm-list (max-width: 830px)": {
      display: "none",
    },
  },
  cellHidden: {
    "@container llm-list (max-width: 472px)": {
      display: "none",
    },
  },
  actionsWide: {
    "@container llm-list (max-width: 830px)": {
      gridColumn: "1 / -1",
      justifyContent: "flex-start",
    },
  },

  skeletonOffset: {
    marginBlockStart: spacingVars["--spacing-1-5"],
  },
  skeletonOffsetTall: {
    marginBlockStart: STEP_14,
  },

  fitTone: (color: string) => ({ color }),
});
