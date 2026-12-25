import * as stylex from "@stylexjs/stylex";
import { localSpacingVars, spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

export const routerStyles = stylex.create({
  page: {
    gap: spacingVars["--spacing-4"],
    minWidth: 0,
  },
  stack: {
    gap: localSpacingVars["--spacing-3-5"],
    minWidth: 0,
  },
  heroBody: {
    display: "grid",
    gridTemplateColumns: {
      default: "minmax(0, 1fr) auto",
      "@container main (max-width: 640px)": "minmax(0, 1fr)",
    },
    rowGap: spacingVars["--spacing-2"],
    columnGap: spacingVars["--spacing-5"],
    paddingBlockStart: spacingVars["--spacing-5"],
    paddingBlockEnd: spacingVars["--spacing-4"],
    paddingInline: localSpacingVars["--spacing-5-5"],
    minWidth: 0,
  },
  heroLeft: {
    minWidth: 0,
  },
  heroTitle: {
    marginBlockStart: spacingVars["--spacing-3"],
    marginBlockEnd: spacingVars["--spacing-1-5"],
  },
  heroUrl: {
    minWidth: 0,
    wordBreak: {
      default: "normal",
      "@container main (max-width: 640px)": "break-all",
    },
    overflowWrap: "anywhere",
  },
  heroIntro: {
    marginBlockStart: spacingVars["--spacing-2"],
    marginBlockEnd: 0,
    maxWidth: `calc(${spacingVars["--spacing-10"]} * 14)`,
  },
  heroActions: {
    alignSelf: "start",
    justifyContent: {
      default: "flex-end",
      "@container main (max-width: 640px)": "flex-start",
    },
    flexShrink: 0,
  },
  heroMeta: {
    paddingBlock: localSpacingVars["--spacing-2-5"],
    paddingInline: localSpacingVars["--spacing-5-5"],
    columnGap: {
      default: spacingVars["--spacing-6"],
      "@container main (max-width: 640px)": spacingVars["--spacing-4"],
    },
    rowGap: spacingVars["--spacing-1-5"],
    minWidth: 0,
  },
  metaValue: {
    minWidth: 0,
    overflowWrap: "anywhere",
  },
  card: {
    paddingBlock: spacingVars["--spacing-4"],
    paddingInline: localSpacingVars["--spacing-4-5"],
    minWidth: 0,
  },
  cardContent: {
    gap: localSpacingVars["--spacing-2-5"],
    minWidth: 0,
  },
  cardHead: {
    minWidth: 0,
  },
  pushEnd: {
    marginInlineStart: "auto",
    flexShrink: 0,
  },
  flowGrid: {
    display: "grid",
    gridTemplateColumns: {
      default: `auto calc(${spacingVars["--spacing-10"]} + ${spacingVars["--spacing-4"]}) auto calc(${spacingVars["--spacing-10"]} + ${spacingVars["--spacing-4"]}) minmax(0, 1fr)`,
      "@container main (max-width: 980px)": "minmax(0, 1fr)",
    },
    alignItems: "center",
    width: "100%",
    minWidth: 0,
  },
  nodeBox: {
    paddingBlock: localSpacingVars["--spacing-2-5"],
    paddingInline: localSpacingVars["--spacing-3-5"],
    minWidth: 0,
  },
  nodeContent: {
    gap: spacingVars["--spacing-0-5"],
    minWidth: 0,
  },
  wireWrap: {
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    paddingInline: {
      default: spacingVars["--spacing-1-5"],
      "@container main (max-width: 980px)": 0,
    },
    paddingBlock: {
      default: 0,
      "@container main (max-width: 980px)": spacingVars["--spacing-1"],
    },
  },
  wireHorizontal: {
    display: {
      default: "block",
      "@container main (max-width: 980px)": "none",
    },
  },
  wireVertical: {
    display: {
      default: "none",
      "@container main (max-width: 980px)": "inline-flex",
    },
    height: localSpacingVars["--spacing-4-5"],
  },
  modelRow: {
    paddingBlock: localSpacingVars["--spacing-1-75"],
    paddingInline: localSpacingVars["--spacing-2-5"],
    minWidth: 0,
  },
  modelRowGrid: {
    display: "grid",
    gridTemplateColumns: {
      default: "auto minmax(0, 1fr) auto auto",
      "@container main (max-width: 640px)": "auto minmax(0, 1fr) auto",
    },
    alignItems: "center",
    columnGap: localSpacingVars["--spacing-2-5"],
    rowGap: spacingVars["--spacing-1"],
    minWidth: 0,
  },
  modelName: {
    minWidth: 0,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  modelStatus: {
    gridColumn: {
      default: "auto",
      "@container main (max-width: 640px)": "2 / -1",
    },
    minWidth: 0,
    overflowWrap: "anywhere",
  },
  rescanningRow: {
    paddingBlock: spacingVars["--spacing-4"],
  },
  cardHint: {
    marginBlock: 0,
    minWidth: 0,
    overflowWrap: "anywhere",
  },
  bottomGrid: {
    display: "grid",
    gridTemplateColumns: {
      default: "minmax(0, 1.3fr) minmax(0, 1fr)",
      "@container main (max-width: 980px)": "minmax(0, 1fr)",
    },
    gap: localSpacingVars["--spacing-3-5"],
    minWidth: 0,
  },
  connRow: {
    paddingBlock: spacingVars["--spacing-2"],
    minWidth: 0,
  },
  connRowGrid: {
    display: "grid",
    gridTemplateColumns: {
      default: `calc(${spacingVars["--spacing-10"]} * 3 + ${spacingVars["--spacing-7"]}) minmax(0, 1fr) auto`,
      "@container main (max-width: 640px)": "minmax(0, 1fr) auto",
    },
    alignItems: "center",
    columnGap: localSpacingVars["--spacing-2-5"],
    rowGap: spacingVars["--spacing-1-5"],
    minWidth: 0,
  },
  connLabel: {
    gridColumn: {
      default: "auto",
      "@container main (max-width: 640px)": "1 / -1",
    },
    minWidth: 0,
  },
  connCodeWrap: {
    display: "block",
    minWidth: 0,
  },
  connCode: {
    display: "block",
    minWidth: 0,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  effortTabs: {
    alignSelf: "flex-start",
  },
  effortMapRow: {
    paddingBlock: localSpacingVars["--spacing-plan-row-block"],
    paddingInline: spacingVars["--spacing-3"],
    minWidth: 0,
  },
  effortValue: {
    minWidth: 0,
    overflowWrap: "anywhere",
  },
});
