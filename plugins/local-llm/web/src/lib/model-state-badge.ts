import type { StatusDotVariant } from "@soiadeck/ui-system-ts";
import type { MessageKey } from "../i18n/generated/messages.js";
import type { EffectiveModelState } from "./model-lifecycle";

export type DisplayModelState = EffectiveModelState | "failed";

export const MODEL_STATE_DOT: Record<DisplayModelState, StatusDotVariant> = {
  starting: "accent",
  stopping: "warning",
  failed: "error",
  checking: "accent",
  downloading: "accent",
  loading: "accent",
  referenced: "accent",
  running: "success",
  stopped: "neutral",
  unknown: "neutral",
};

export const MODEL_STATE_COLOR: Record<DisplayModelState, string> = {
  starting: "var(--color-accent)",
  stopping: "var(--color-warning)",
  failed: "var(--color-error)",
  checking: "var(--color-accent)",
  downloading: "var(--color-accent)",
  loading: "var(--color-accent)",
  referenced: "var(--color-icon-purple)",
  running: "var(--color-success)",
  stopped: "var(--color-text-disabled)",
  unknown: "var(--color-text-disabled)",
};

export const MODEL_STATE_LABEL_KEY: Record<DisplayModelState, MessageKey> = {
  starting: "local-llm.models.state.starting",
  stopping: "local-llm.models.state.stopping",
  failed: "local-llm.models.state.start-failed",
  checking: "local-llm.models.state.checking",
  downloading: "local-llm.models.state.downloading",
  loading: "local-llm.models.state.loading",
  referenced: "local-llm.models.state.referenced",
  running: "local-llm.models.state.running",
  stopped: "local-llm.models.state.stopped",
  unknown: "local-llm.models.state.unknown",
};

export function isPulsingModelState(state: DisplayModelState): boolean {
  return (
    state === "running" ||
    state === "starting" ||
    state === "stopping" ||
    state === "loading" ||
    state === "downloading"
  );
}
