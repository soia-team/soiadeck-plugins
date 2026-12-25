import * as stylex from "@stylexjs/stylex";
import { spacingVars } from "@soiadeck/ui-system-ts/tokens.stylex";

export const llmTabsRow = stylex.create({
  row: { marginBlockEnd: spacingVars["--spacing-4"] },
}).row;
