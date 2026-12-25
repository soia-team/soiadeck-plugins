import * as stylex from "@stylexjs/stylex";
import { localSpacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

export const servicesStyles = stylex.create({
  row: {
    paddingBlock: localSpacingVars["--spacing-2-5"],
    paddingInline: localSpacingVars["--spacing-4-5"],
    minWidth: 0,
  },
  bodyPad: {
    paddingBlock: localSpacingVars["--spacing-3-5"],
    paddingInline: localSpacingVars["--spacing-4-5"],
    minWidth: 0,
  },
  main: {
    flexGrow: 1,
    flexShrink: 1,
    flexBasis: 0,
    minWidth: 0,
  },
  truncate: {
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  badge: {
    flexShrink: 0,
  },
});
