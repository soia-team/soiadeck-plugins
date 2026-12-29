import * as stylex from "@stylexjs/stylex";
import {
  borderVars,
  colorVars,
  localColorVars,
  localRadiusVars,
  localSpacingVars,
  radiusVars,
  shadowVars,
  spacingVars,
} from "@soiadeck/ui-system-ts/tokens.stylex";

/** Layout and token-backed styles for the model detail view. */
export const modelDetailStyles = stylex.create({
  page: {
    width: "100%",
    minWidth: 0,
  },

  /* ── Header tags & triple metadata ───────────────────────── */
  headerTags: {
    display: "inline-flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    flexWrap: "wrap",
  },
  headerMeta: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    columnGap: spacingVars["--spacing-2"],
    rowGap: spacingVars["--spacing-1"],
    minWidth: 0,
  },
  headerMetaSep: {
    color: colorVars["--color-text-secondary"],
  },
  headerMetaPath: {
    overflowWrap: "anywhere",
  },

  /* ── 5th KPI cell: machine fit card inside StatGrid strip ── */
  fitCell: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1-5"],
    paddingBlock: localSpacingVars["--spacing-3-5"],
    paddingInline: localSpacingVars["--spacing-4-5"],
    minWidth: 0,
    backgroundColor: colorVars["--color-background-green"],
    "@container stat-strip (max-width: 980px)": {
      gridColumn: "1 / -1",
    },
    "@container stat-strip (max-width: 520px)": {
      flex: "0 0 72%",
      boxSizing: "content-box",
      scrollSnapAlign: "start",
      gridColumn: "auto",
    },
  },
  fitCellNeutral: {
    backgroundColor: colorVars["--color-background-muted"],
  },
  fitCellWarn: {
    backgroundColor: colorVars["--color-background-orange"],
  },
  fitCellBad: {
    backgroundColor: colorVars["--color-background-red"],
  },
  fitNote: {
    overflowWrap: "anywhere",
    whiteSpace: "normal",
  },
  kpiScrollHint: {
    display: {
      default: "none",
      "@container main (max-width: 520px)": "block",
    },
  },

  /* ── Middle 2:1 row: triple charts + 5-week heatmap ──────── */
  middleRow: {
    display: "grid",
    gridTemplateColumns: {
      default: "minmax(0, 1.7fr) minmax(0, 1fr)",
      "@container main (max-width: 980px)": "minmax(0, 1fr)",
    },
    gap: spacingVars["--spacing-4"],
    alignItems: "stretch",
    minWidth: 0,
  },
  curvesGrid: {
    display: "grid",
    gridTemplateColumns: {
      default: "repeat(3, minmax(0, 1fr))",
      "@container main (min-width: 641px) and (max-width: 980px)": "repeat(2, minmax(0, 1fr))",
      "@container main (max-width: 640px)": "minmax(0, 1fr)",
    },
    gap: localSpacingVars["--spacing-3-5"],
    minWidth: 0,
  },
  curvePane: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1-5"],
    minWidth: 0,
  },
  chartFoot: {
    columnGap: spacingVars["--spacing-5"],
    rowGap: spacingVars["--spacing-1"],
    marginBlockStart: spacingVars["--spacing-3"],
  },

  /* ── 7x5 availability heatmap matrix ─────────────────────── */
  availabilityCard: {
    overflow: "visible",
    minWidth: 0,
  },
  heatmapWrap: {
    position: "relative",
    minWidth: 0,
  },
  heatmapGrid: {
    display: "grid",
    gridTemplateColumns: {
      default: "repeat(7, minmax(0, 30px))",
      "@container main (max-width: 640px)": "repeat(7, minmax(0, 1fr))",
    },
    gap: spacingVars["--spacing-1-5"],
    justifyContent: "start",
    width: "100%",
    maxWidth: "100%",
  },
  heatmapCell: {
    appearance: "none",
    display: "block",
    padding: 0,
    borderWidth: 0,
    boxSizing: "border-box",
    width: "100%",
    aspectRatio: "1",
    borderRadius: radiusVars["--radius-element"],
    cursor: "pointer",
    "@media (hover: hover)": {
      ":hover": {
        outlineWidth: borderVars["--border-width"],
        outlineStyle: "solid",
        outlineColor: colorVars["--color-text-primary"],
        outlineOffset: borderVars["--border-width"],
      },
    },
    ":focus-visible": {
      outlineWidth: spacingVars["--spacing-0-5"],
      outlineStyle: "solid",
      outlineColor: colorVars["--color-accent"],
      outlineOffset: borderVars["--border-width"],
    },
  },
  cellOk: { backgroundColor: colorVars["--color-success"] },
  cellWarn: { backgroundColor: colorVars["--color-warning"] },
  cellBad: { backgroundColor: colorVars["--color-error"] },
  cellUntested: { backgroundColor: colorVars["--color-accent"] },
  cellNone: { backgroundColor: localColorVars["--line-2"] },

  /* Popover clamped inside the heatmap container */
  dayPop: {
    position: "absolute",
    insetBlockEnd: `calc(100% + ${spacingVars["--spacing-2"]})`,
    zIndex: 5,
    transform: "translateX(-50%)",
    minWidth: localSpacingVars["--size-log-kv-attr-key"],
    maxWidth: localSpacingVars["--size-composer-note"],
    borderRadius: radiusVars["--radius-container"],
    boxShadow: shadowVars["--shadow-med"],
    whiteSpace: "normal",
    pointerEvents: "none",
  },
  dayPopInner: {
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-3"],
  },
  dayPopSwatch: {
    width: spacingVars["--spacing-2"],
    height: spacingVars["--spacing-2"],
    borderRadius: localRadiusVars["--radius-swatch"],
    flexShrink: 0,
  },
  dayPopVal: {
    marginInlineStart: "auto",
  },
  legendGrid: {
    display: "flex",
    flexWrap: "wrap",
    columnGap: spacingVars["--spacing-3"],
    rowGap: spacingVars["--spacing-1"],
    marginBlockStart: spacingVars["--spacing-3"],
  },
  legendItem: {
    display: "inline-flex",
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
  },
  legendSwatch: {
    width: spacingVars["--spacing-2"],
    height: spacingVars["--spacing-2"],
    borderRadius: localRadiusVars["--radius-swatch"],
    flexShrink: 0,
  },
  swatchNone: {
    backgroundColor: colorVars["--color-border"],
  },

  /* ── Lower 2x2 cards ─────────────────────────────────────── */
  lowerRow: {
    display: "grid",
    gridTemplateColumns: {
      default: "repeat(2, minmax(0, 1fr))",
      "@container main (max-width: 980px)": "minmax(0, 1fr)",
    },
    gap: spacingVars["--spacing-4"],
    alignItems: "start",
    minWidth: 0,
  },
  flushCardBody: {
    overflowX: "auto",
  },
  eventList: {
    display: "flex",
    flexDirection: "column",
    minWidth: 0,
  },
  eventRow: {
    display: "flex",
    alignItems: "center",
    gap: localSpacingVars["--spacing-2-5"],
    paddingBlock: localSpacingVars["--spacing-2-5"],
    paddingInline: localSpacingVars["--spacing-4-5"],
    borderBlockEndWidth: borderVars["--border-width"],
    borderBlockEndStyle: "solid",
    borderBlockEndColor: localColorVars["--line-2"],
    minWidth: 0,
    ":last-child": {
      borderBlockEndWidth: 0,
    },
  },
  eventTime: {
    flexShrink: 0,
    minWidth: `calc(${spacingVars["--spacing-12"]} + ${spacingVars["--spacing-6"]})`,
  },
  eventName: {
    flexShrink: 0,
    minWidth: `calc(${spacingVars["--spacing-12"]} + ${spacingVars["--spacing-2"]})`,
  },
  alignEnd: {
    textAlign: "end",
  },
  eventNote: {
    flex: "1 1 auto",
    minWidth: 0,
    overflowWrap: "anywhere",
    whiteSpace: "normal",
  },
  assetsCardBody: {
    paddingBlockStart: spacingVars["--spacing-1"],
  },
  cardNote: {
    marginBlockStart: spacingVars["--spacing-2"],
    overflowWrap: "anywhere",
  },
  trustSection: {
    marginBlockStart: spacingVars["--spacing-2"],
    paddingBlockStart: spacingVars["--spacing-2"],
  },
  trustRow: {
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacingVars["--spacing-2"],
  },
  trustState: {
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    minWidth: 0,
  },
  trustAudit: {
    marginBlockStart: spacingVars["--spacing-1"],
    overflowWrap: "anywhere",
  },
  stateReferenced: {
    backgroundColor: colorVars["--color-icon-purple"],
  },
  launchParamsBody: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-2"],
    minWidth: 0,
  },
  launchParamsToggle: {
    alignSelf: "flex-start",
  },
  popAt: (offset: number) => ({ insetInlineStart: offset }),
});
