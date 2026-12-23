import * as stylex from "@stylexjs/stylex";
import { localSpacingVars, spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

export const networkStyles = stylex.create({

  dataTable: {
    width: "100%",
  },

  cell: {
    display: "flex",
    flexDirection: "column",
    alignItems: "flex-end",
    flex: "none",
    width: 92,
    whiteSpace: "nowrap",
    "@container monitor-frame (max-width: 760px)": {
      width: 64,
    },
  },

  cellRest: {
    display: { default: "flex", "@container monitor-frame (max-width: 760px)": "none" },
  },

  cellWide: {
    width: 130,
    display: { default: "flex", "@container monitor-frame (max-width: 1000px)": "none" },
  },

  cells: {
    display: "flex",
    alignItems: "center",
    gap: localSpacingVars["--spacing-3-5"],
  },

  panelAction: {
    flex: "1 1 0",
    height: 34,
    minHeight: 34,
  },

  grow: {
    flex: "1 1 0",
    minWidth: 0,
  },

  shareBar: {
    width: 60,
    flex: "none",
  },

  bar: {
    flex: 1,
    minWidth: 0,
  },

  percent: {
    flex: "none",
    width: 46,
    textAlign: "end",
  },

  dayLabel: {
    flex: "none",
    width: 44,
  },
  dayValue: {
    flex: "none",
    width: 76,
    textAlign: "end",
  },

  reasonCell: {
    maxWidth: 420,
  },

  rangeGap: {
    marginInlineEnd: spacingVars["--spacing-1"],
  },

  toolButton: {
    width: 30,
    height: 30,
    minWidth: 30,
    minHeight: 30,
  },

  flushList: {
    gap: 0,
  },

  note: {
    marginBlockStart: spacingVars["--spacing-2"],
  },

  planSectionHeading: {
    marginBlockStart: spacingVars["--spacing-2"],
  },
});
