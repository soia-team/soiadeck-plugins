import type { PluginRouteProps } from "@soiadeck/plugin-api-ts";
import { BrowserHostPane } from "./pages/BrowserHost/BrowserHostPane";
import type { ComposerAttachCallback } from "./pages/BrowserHost/bridge";

const DEFAULT_SESSION_ID = "default";

export interface WorkspacePanelProps extends PluginRouteProps {
  readonly onAttachToComposer?: ComposerAttachCallback;
  readonly onOpenSession?: (sessionId: string) => void;
}

export function WorkspacePanel(props: WorkspacePanelProps) {
  const rawSessionId =
    props.view.sub && props.view.sub.trim().length > 0
      ? props.view.sub
      : props.view.arg && props.view.arg.trim().length > 0
        ? props.view.arg
        : DEFAULT_SESSION_ID;
  const sessionId = rawSessionId.trim();
  return (
    <BrowserHostPane
      sessionId={sessionId}
      onAttachToComposer={props.onAttachToComposer}
      onOpenSession={
        props.onOpenSession ??
        ((targetSessionId) => {
          props.navigate({ page: "workbench", sub: "session", arg: targetSessionId });
        })
      }
    />
  );
}

/** Alias kept aligned with the PluginFrame contribution export convention. */
export const PluginBrowserHostPanel = WorkspacePanel;
