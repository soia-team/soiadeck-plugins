import * as stylex from "@stylexjs/stylex";
import { localSpacingVars, spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

/** Layout styles for the model market detail page. */
export const marketDetailStyles = stylex.create({
  page: {
    containerName: "main",
    containerType: "inline-size",
    minWidth: 0,
  },
  r21: {
    display: "grid",
    gridTemplateColumns: "minmax(0, 1.7fr) minmax(0, 1fr)",
    gap: spacingVars["--spacing-4"],
    "@container main (max-width: 980px)": {
      gridTemplateColumns: "minmax(0, 1fr)",
    },
  },
  flushContent: {
    gap: 0,
  },
  tfootRow: {
    paddingInline: localSpacingVars["--spacing-4-5"],
    alignItems: "center",
    justifyContent: "space-between",
    gap: spacingVars["--spacing-2"],
    flexWrap: "wrap",
  },
  svrRow: {
    paddingBlock: localSpacingVars["--spacing-2-5"],
    paddingInline: localSpacingVars["--spacing-4-5"],
    alignItems: "center",
    gap: localSpacingVars["--spacing-2-5"],
    minWidth: 0,
  },
  svrMain: {
    flex: "1 1 auto",
    minWidth: 0,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  fitScroll: {
    overflowX: "auto",
    "--container-padding-block-start": 0,
    "--container-padding-block-end": 0,
  },
  fitEmptyCell: {
    paddingBlock: spacingVars["--spacing-4"],
    paddingInline: localSpacingVars["--spacing-4-5"],
  },
  filesScroll: {
    maxHeight: 280,
    overflowY: "auto",
  },
  quantsScroll: {
    maxHeight: 320,
    overflowY: "auto",
  },
  localBody: {
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: localSpacingVars["--spacing-4-5"],
  },
  path: {
    overflowWrap: "anywhere",
  },
  readmeBody: {
    paddingBlock: spacingVars["--spacing-4"],
    paddingInline: localSpacingVars["--spacing-4-5"],
  },
  readmeScroll: {
    maxHeight: 520,
    overflowY: "auto",
    paddingInlineEnd: spacingVars["--spacing-1"],
    "--container-padding-block-start": 0,
    "--container-padding-block-end": 0,
  },
  quantLink: {
    minWidth: 0,
    maxWidth: "100%",
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  skelBody: {
    paddingBlock: spacingVars["--spacing-4"],
    paddingInline: localSpacingVars["--spacing-4-5"],
  },
});
