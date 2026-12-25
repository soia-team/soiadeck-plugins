import type { StatusDotVariant } from "@soiadeck/ui-system-ts";
import type { MessageKey } from "../i18n/generated/messages.js";
import type { Model } from "../types/dto";

export const MODEL_STATE_DOT: Record<Model["state"], StatusDotVariant> = {
  checking: "accent",
  downloading: "accent",
  loading: "accent",
  referenced: "accent",
  running: "success",
  stopped: "neutral",
  unknown: "neutral",
};

export const MODEL_STATE_COLOR: Record<Model["state"], string> = {
  checking: "var(--color-accent)",
  downloading: "var(--color-accent)",
  loading: "var(--color-accent)",
  referenced: "var(--color-icon-purple)",
  running: "var(--color-success)",
  stopped: "var(--color-text-disabled)",
  unknown: "var(--color-text-disabled)",
};

export const MODEL_STATE_LABEL_KEY: Record<Model["state"], MessageKey> = {
  checking: "local-llm.models.state.checking",
  downloading: "local-llm.models.state.downloading",
  loading: "local-llm.models.state.loading",
  referenced: "local-llm.models.state.referenced",
  running: "local-llm.models.state.running",
  stopped: "local-llm.models.state.stopped",
  unknown: "local-llm.models.state.unknown",
};
