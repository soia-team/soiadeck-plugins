import * as stylex from "@stylexjs/stylex";
import {
  borderVars,
  colorVars,
  radiusVars,
  spacingVars,
} from "@soiadeck/ui-system-ts/tokens.stylex";

export const dialogStyles = stylex.create({
  dialogBody: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-3"],
    minWidth: 0,
  },
  dialogActions: {
    display: "flex",
    flexWrap: "wrap",
    justifyContent: "flex-end",
    gap: spacingVars["--spacing-2"],
  },
  path: {
    display: "block",
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-3"],
    borderWidth: borderVars["--border-width"],
    borderStyle: "solid",
    borderColor: colorVars["--color-border"],
    borderRadius: radiusVars["--radius-element"],
    backgroundColor: colorVars["--color-background-card"],
    overflowWrap: "anywhere",
    whiteSpace: "pre-wrap",
  },
  fitOk: {
    color: colorVars["--color-success"],
  },
  fitWarn: {
    color: colorVars["--color-warning"],
  },
  fitDanger: {
    color: colorVars["--color-error"],
  },


  paragraph: {
    marginBlock: 0,
    marginInline: 0,
  },
  manageActs: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
  },
  manageHint: {
    marginInlineStart: "auto",
  },
  manageCards: {
    display: "grid",
    gap: spacingVars["--spacing-3"],
  },
  manageCardActs: {
    display: "flex",
    gap: spacingVars["--spacing-2"],
    marginBlockStart: spacingVars["--spacing-2"],
  },
  probeGrid: {
    display: "grid",
    gridTemplateColumns: "auto 1fr",
    rowGap: spacingVars["--spacing-1-5"],
    columnGap: spacingVars["--spacing-4"],
    marginBlockStart: spacingVars["--spacing-2"],
  },
  footerLead: {
    marginInlineEnd: "auto",
  },
  sectionHeading: {
    marginBlockStart: spacingVars["--spacing-1"],
  },
  inlineStack: {
    display: "flex",
    flexWrap: "wrap",
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    minWidth: 0,
  },
  dirOptionWrap: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1"],
    minWidth: 0,
  },
  wrapCode: {
    overflowWrap: "anywhere",
    wordBreak: "break-word",
    minWidth: 0,
  },
  unknownList: {
    display: "flex",
    flexDirection: "column",
    gap: spacingVars["--spacing-1"],
  },
  footerWrap: {
    flexWrap: "wrap",
  },
  footerActions: {
    marginInlineStart: "auto",
    flexWrap: "wrap",
    justifyContent: "flex-end",
    flexShrink: 0,
  },
});
