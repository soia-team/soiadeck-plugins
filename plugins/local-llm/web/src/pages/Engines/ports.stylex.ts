import * as stylex from "@stylexjs/stylex";
import { localSpacingVars, spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

export const portsStyles = stylex.create({
  portsTable: {
    width: "100%",
  },
  bodyPad: {
    paddingBlock: localSpacingVars["--spacing-3-5"],
    paddingInline: localSpacingVars["--spacing-4-5"],
    minWidth: 0,
  },
  headerCellCompact: {
    paddingInline: spacingVars["--spacing-2"],
  },
  headerEnd: {
    textAlign: "end",
    paddingInline: spacingVars["--spacing-2"],
  },
  dotColHeader: {
    paddingInlineEnd: spacingVars["--spacing-1"],
  },
  sortButton: {
    paddingBlock: 0,
    paddingInline: 0,
    minHeight: 0,
  },
  phoneDotCell: {
    paddingInlineEnd: spacingVars["--spacing-1"],
  },
  phoneAutoCell: {
    paddingInline: spacingVars["--spacing-2"],
  },
  processCell: {
    paddingInline: spacingVars["--spacing-2"],
    minWidth: 0,
    maxWidth: "100%",
  },
  phonePurposeCell: {
    paddingInline: spacingVars["--spacing-2"],
    "@container main (max-width: 640px)": {
      minWidth: "max-content",
      whiteSpace: "nowrap",
    },
  },
  rolesGrid: {
    display: "grid",
    gridTemplateColumns: {
      default: "repeat(2, minmax(0, 1fr))",
      "@container main (max-width: 980px)": "minmax(0, 1fr)",
    },
    gap: spacingVars["--spacing-3"],
    minWidth: 0,
  },
  roleCard: {
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: localSpacingVars["--spacing-3-5"],
    minWidth: 0,
  },
  roleMeta: {
    flexGrow: 1,
    flexShrink: 1,
    minWidth: 0,
  },
  roleInputWrap: {
    flexShrink: 0,
  },
  roleSource: {
    minWidth: 0,
    overflowWrap: "anywhere",
  },
});
