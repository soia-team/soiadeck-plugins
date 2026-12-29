import * as stylex from "@stylexjs/stylex";
import { localSpacingVars, spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

export const modelsSummaryStyles = stylex.create({
  grid: {
    display: "grid",
    gridTemplateColumns: {
      default: "minmax(0, 2fr) minmax(0, 1fr)",
      "@container main (max-width: 900px)": "minmax(0, 1fr)",
    },
    gap: localSpacingVars["--spacing-3-5"],
    marginBlockEnd: spacingVars["--spacing-4"],
    minWidth: 0,
  },
  cardBody: {
    display: "flex",
    flexDirection: "column",
    gap: localSpacingVars["--spacing-2-5"],
    minWidth: 0,
  },
  metricRow: {
    display: "flex",
    alignItems: "baseline",
    flexWrap: "wrap",
    gap: spacingVars["--spacing-2"],
    minWidth: 0,
  },
  metricWarn: {
    marginInlineStart: "auto",
  },
  subLine: {
    overflowWrap: "break-word",
  },
  replyExcerpt: {
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
    minWidth: 0,
  },
  rowSubMetric: {
    marginBlockStart: spacingVars["--spacing-0-5"],
  },
  downloadWrap: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1"],
    minWidth: 0,
  },
});
