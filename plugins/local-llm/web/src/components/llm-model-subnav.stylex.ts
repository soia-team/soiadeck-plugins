import * as stylex from "@stylexjs/stylex";
import { borderVars, spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

export const llmModelSubNavStyles = stylex.create({
  bar: {
    flexWrap: "wrap",
    columnGap: spacingVars["--spacing-4"],
    rowGap: spacingVars["--spacing-1"],
    marginBlockEnd: spacingVars["--spacing-3"],
  },
  modelName: {
    maxWidth: `calc(${spacingVars["--spacing-10"]} * 7)`,
    minWidth: 0,
    overflow: "hidden",
    textOverflow: "ellipsis",
    whiteSpace: "nowrap",
  },
  tabsWrap: {
    minWidth: 0,
    maxWidth: "100%",
    overflowX: "auto",
    marginBlockEnd: `calc(${borderVars["--border-width"]} * -1)`,
  },
});
