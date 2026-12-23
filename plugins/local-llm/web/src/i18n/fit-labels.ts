export const FIT_LABEL_KEYS = {
  roomy: "local-llm.install-dialog.fit.roomy",
  fits: "local-llm.install-dialog.fit.ok",
  tight: "local-llm.install-dialog.fit.tight",
  over: "local-llm.install-dialog.fit.over",
} as const;

/** Protocol label type derives from this existing owner mapping. */
export type FitLabel = keyof typeof FIT_LABEL_KEYS;
export type FitToneKey = (typeof FIT_LABEL_KEYS)[FitLabel];
