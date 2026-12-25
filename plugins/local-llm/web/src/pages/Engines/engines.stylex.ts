import * as stylex from "@stylexjs/stylex";
import { localSpacingVars, spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

export const enginesStyles = stylex.create({
  page: {
    boxSizing: "border-box",
    width: "100%",
    minWidth: 0,
    maxWidth: "var(--reading-page-max, none)",
    marginInlineStart: "var(--reading-page-margin-start, auto)",
    marginInlineEnd: "var(--reading-page-margin-end, auto)",
    "@container main (max-width: 640px)": {
      gap: spacingVars["--spacing-3"],
    },
  },
  twoCol: {
    display: "grid",
    gridTemplateColumns: {
      default: "repeat(2, minmax(0, 1fr))",
      "@container main (max-width: 980px)": "minmax(0, 1fr)",
    },
    gap: {
      default: spacingVars["--spacing-4"],
      "@container main (max-width: 640px)": spacingVars["--spacing-3"],
    },
    minWidth: 0,
  },
  engineGrid: {
    display: "grid",
    gridTemplateColumns: {
      default: "repeat(5, minmax(0, 1fr))",
      "@container main (min-width: 641px) and (max-width: 980px)": "repeat(3, minmax(0, 1fr))",
      "@container main (max-width: 640px)": "minmax(0, 1fr)",
    },
    gap: spacingVars["--spacing-3"],
    minWidth: 0,
  },
  accelGrid2: {
    display: "grid",
    gridTemplateColumns: {
      default: "repeat(2, minmax(0, 1fr))",
      "@container main (max-width: 640px)": "minmax(0, 1fr)",
    },
    gap: {
      default: spacingVars["--spacing-4"],
      "@container main (max-width: 640px)": spacingVars["--spacing-3"],
    },
    minWidth: 0,
  },
  accelGrid3: {
    display: "grid",
    gridTemplateColumns: {
      default: "repeat(3, minmax(0, 1fr))",
      "@container main (min-width: 641px) and (max-width: 980px)": "repeat(2, minmax(0, 1fr))",
      "@container main (max-width: 640px)": "minmax(0, 1fr)",
    },
    gap: {
      default: spacingVars["--spacing-4"],
      "@container main (max-width: 640px)": spacingVars["--spacing-3"],
    },
    minWidth: 0,
  },
  envCard: {
    paddingBlock: localSpacingVars["--spacing-2-5"],
    paddingInline: spacingVars["--spacing-3"],
    minWidth: 0,
  },
  venvPackages: {
    display: "grid",
    gridTemplateColumns: {
      default: "repeat(2, minmax(0, 1fr))",
      "@container main (max-width: 640px)": "minmax(0, 1fr)",
    },
    columnGap: spacingVars["--spacing-4"],
    minWidth: 0,
  },
  venvField: {
    flexGrow: 1,
    flexShrink: 1,
    flexBasis: "100%",
    minWidth: 0,
  },
  venvConfirm: {
    paddingBlock: spacingVars["--spacing-2"],
    paddingInline: spacingVars["--spacing-3"],
    minWidth: 0,
  },
  engineCard: {
    paddingBlock: localSpacingVars["--spacing-3-5"],
    paddingInline: localSpacingVars["--spacing-3-5"],
    minWidth: 0,
    height: "100%",
  },
  engineCardBody: {
    display: "flex",
    flexDirection: "column",
    gap: localSpacingVars["--spacing-2-5"],
    height: "100%",
    minWidth: 0,
  },
  engineDesc: {
    flexGrow: 1,
  },
  engineBadge: {
    marginInlineStart: "auto",
    flexShrink: 0,
  },
  engineCode: {
    alignSelf: "flex-start",
  },
  engineWrap: {
    overflowWrap: "anywhere",
  },
  truncate: {
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  grow: {
    flexGrow: 1,
    flexShrink: 1,
    flexBasis: 0,
    minWidth: 0,
  },
  pushEnd: {
    marginInlineStart: "auto",
  },
  footNote: {
    textAlign: "center",
    paddingBlockStart: spacingVars["--spacing-1"],
    paddingBlockEnd: spacingVars["--spacing-2"],
  },
});
