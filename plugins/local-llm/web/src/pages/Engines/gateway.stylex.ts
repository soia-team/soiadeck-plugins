import * as stylex from "@stylexjs/stylex";
import { localSpacingVars, spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

export const gatewayStyles = stylex.create({
  columns: {
    display: "grid",
    gridTemplateColumns: {
      default: "minmax(0, 1fr) minmax(0, 1.5fr) minmax(0, 1fr)",
      "@container main (max-width: 980px)": "minmax(0, 1fr)",
    },
    gap: {
      default: spacingVars["--spacing-5"],
      "@container main (max-width: 640px)": spacingVars["--spacing-4"],
    },
    minWidth: 0,
  },
  col: {
    minWidth: 0,
  },
  endpointRow: {
    paddingBlock: spacingVars["--spacing-1-5"],
    minWidth: 0,
    flexWrap: {
      default: "nowrap",
      "@container main (max-width: 640px)": "wrap",
    },
  },
  endpointKey: {
    minWidth: `calc(${spacingVars["--spacing-12"]} + ${spacingVars["--spacing-6"]})`,
    flexShrink: 0,
  },
  endpointCode: {
    overflowWrap: "anywhere",
    minWidth: 0,
    flexShrink: 1,
  },
  endpointNote: {
    flexGrow: 1,
    flexShrink: 1,
    flexBasis: {
      default: 0,
      "@container main (max-width: 640px)": "100%",
    },
    minWidth: 0,
    overflow: {
      default: "hidden",
      "@container main (max-width: 640px)": "visible",
    },
    textOverflow: {
      default: "ellipsis",
      "@container main (max-width: 640px)": "clip",
    },
    whiteSpace: {
      default: "nowrap",
      "@container main (max-width: 640px)": "normal",
    },
  },
  bindRow: {
    paddingBlock: localSpacingVars["--spacing-1-75"],
    minWidth: 0,
  },
  bindName: {
    flexGrow: 1,
    flexShrink: 1,
    flexBasis: 0,
    minWidth: 0,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  pushEnd: {
    marginInlineStart: "auto",
    flexShrink: 0,
    whiteSpace: "nowrap",
  },
  wrapText: {
    overflowWrap: "anywhere",
  },
});
