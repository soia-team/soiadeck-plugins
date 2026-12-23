export const FIT_LABEL_KEYS = {
  宽裕: "local-llm.install-dialog.fit.roomy",
  合适: "local-llm.install-dialog.fit.ok",
  紧张: "local-llm.install-dialog.fit.tight",
  超限: "local-llm.install-dialog.fit.over",
} as const;

/** Protocol label type derives from this existing owner mapping. */
export type FitLabel = keyof typeof FIT_LABEL_KEYS;
export type FitToneKey = (typeof FIT_LABEL_KEYS)[FitLabel];
