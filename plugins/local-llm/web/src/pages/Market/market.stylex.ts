import * as stylex from "@stylexjs/stylex";
import {
  borderVars,
  colorVars,
  localColorVars,
  localSpacingVars,
  spacingVars,
} from "@soiadeck/ui-system-ts/tokens.stylex";

/** Layout styles for the Local LLM market list and table rows. */
export const marketStyles = stylex.create({
  page: {
    containerName: "main",
    containerType: "inline-size",
    minWidth: 0,
  },
  headSearch: {
    minWidth: 220,
    "@container main (max-width: 520px)": {
      minWidth: 0,
      width: "100%",
    },
  },
  machCard: {
    paddingBlock: localSpacingVars["--spacing-2-5"],
    paddingInline: localSpacingVars["--spacing-3-5"],
  },
  filtCard: {
    paddingBlock: localSpacingVars["--spacing-3-5"],
    paddingInline: localSpacingVars["--spacing-4-5"],
  },
  filtRow: {
    alignItems: "center",
    columnGap: spacingVars["--spacing-6"],
    rowGap: spacingVars["--spacing-2"],
    flexWrap: "wrap",
    minWidth: 0,
  },
  filtGroup: {
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    flexWrap: "wrap",
    minWidth: 0,
  },
  ctxNote: {
    minWidth: 0,
  },
  sortBox: {
    marginInlineStart: "auto",
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    flexWrap: "wrap",
    "@container main (max-width: 520px)": {
      marginInlineStart: 0,
    },
  },
  activeRow: {
    paddingBlockStart: localSpacingVars["--spacing-2-5"],
    alignItems: "center",
    gap: spacingVars["--spacing-1-5"],
    flexWrap: "wrap",
  },
  clearLink: {
    marginInlineStart: spacingVars["--spacing-1-5"],
  },
  anchor: {
    height: 0,
    scrollMarginBlockStart: spacingVars["--spacing-10"],
  },
  flushContent: {
    gap: 0,
  },
  tableScroll: {
    minWidth: 0,
    "@container main (max-width: 980px)": {
      overflowX: "auto",
    },
    "@container main (max-width: 520px)": {
      overflowX: "visible",
    },
  },
  tableHead: {
    display: "grid",
    gridTemplateColumns: "minmax(240px, 2.6fr) 70px 110px 136px 130px 230px",
    gap: localSpacingVars["--spacing-3-5"],
    alignItems: "center",
    paddingInline: localSpacingVars["--spacing-4-5"],
    minHeight: spacingVars["--spacing-9"],
    backgroundColor: localColorVars["--line-2"],
    borderBlockEndWidth: borderVars["--border-width"],
    borderBlockEndStyle: "solid",
    borderBlockEndColor: colorVars["--color-border"],
    "@container main (max-width: 980px)": {
      minWidth: 960,
    },
    "@container main (max-width: 520px)": {
      display: "none",
      minWidth: 0,
    },
  },
  tableRow: {
    display: "grid",
    gridTemplateColumns: "minmax(240px, 2.6fr) 70px 110px 136px 130px 230px",
    gap: localSpacingVars["--spacing-3-5"],
    alignItems: "center",
    paddingBlock: localSpacingVars["--spacing-2-5"],
    paddingInline: localSpacingVars["--spacing-4-5"],
    minHeight: 66,
    borderBlockEndWidth: borderVars["--border-width"],
    borderBlockEndStyle: "solid",
    borderBlockEndColor: localColorVars["--line-2"],
    "@media (hover: hover)": {
      ":hover": {
        backgroundColor: colorVars["--color-background-muted"],
      },
    },
    "@container main (max-width: 980px)": {
      minWidth: 960,
    },
    "@container main (max-width: 520px)": {
      gridTemplateColumns: "minmax(0, 1fr) auto",
      minWidth: 0,
      rowGap: spacingVars["--spacing-1-5"],
      paddingBlock: spacingVars["--spacing-3"],
      paddingInline: spacingVars["--spacing-4"],
    },
  },
  midCell: {
    minWidth: 0,
    "@container main (max-width: 520px)": {
      display: "none",
    },
  },
  cell: {
    minWidth: 0,
  },
  modelNameRow: {
    minWidth: 0,
    alignItems: "center",
    gap: spacingVars["--spacing-1"],
  },
  modelIdBtn: {
    minWidth: 0,
    maxWidth: "100%",
    textAlign: "start",
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  badges: {
    marginBlockStart: spacingVars["--spacing-1"],
    gap: spacingVars["--spacing-1"],
    flexWrap: "wrap",
    alignItems: "center",
  },
  taskCell: {
    alignItems: "center",
    justifyContent: "flex-end",
    gap: spacingVars["--spacing-1-5"],
    minWidth: 0,
  },
  prog: {
    flex: "1 1 auto",
    minWidth: 0,
    gap: localSpacingVars["--spacing-1-25"],
  },
  progHead: {
    alignItems: "center",
    gap: spacingVars["--spacing-2"],
    minWidth: 0,
  },
  progMeta: {
    minWidth: 0,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  progCancel: {
    marginInlineStart: "auto",
  },
  mkNote: {
    paddingBlock: localSpacingVars["--spacing-2-5"],
    paddingInline: localSpacingVars["--spacing-4-5"],
  },
  pager: {
    paddingBlock: spacingVars["--spacing-3"],
    paddingInline: spacingVars["--spacing-4"],
  },
  badgeLine: {
    alignItems: "flex-start",
    gap: spacingVars["--spacing-0-5"],
  },
  fitNum: {
    textAlign: "end",
  },
  fitRowOn: {
    backgroundColor: colorVars["--color-accent-muted"],
  },
});
