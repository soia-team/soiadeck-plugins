import type { PluginRouteProps } from "@soiadeck/plugin-api-ts";
import { IosSimPane } from "./pages/IosSim/IosSimPane";
import type { ComposerAttachmentPayload } from "./pages/IosSim/types";

const DEFAULT_SESSION_ID = "default";

export interface WorkspacePanelProps extends PluginRouteProps {
  readonly onAttachToComposer?: (payload: ComposerAttachmentPayload) => void;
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
    <IosSimPane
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

/** Backward-compatible alias for the WorkspacePanel sandbox export. */
export const PluginIosSimulatorPanel = WorkspacePanel;
