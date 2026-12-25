import * as stylex from "@stylexjs/stylex";
import { colorVars } from "@soiadeck/ui-system-ts/tokens.stylex";
import { Markdown } from "@soiadeck/ui-system-ts";

const styles = stylex.create({
  readme: {
    color: colorVars["--color-text-secondary"],
  },
});

export function Readme({ text }: { text: string }) {
  return (
    <Markdown xstyle={styles.readme} density="compact" headingLevelStart={3} data-testid="model-readme">
      {text}
    </Markdown>
  );
}
