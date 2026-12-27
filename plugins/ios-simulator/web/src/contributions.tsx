import type { PluginRouteProps } from "@soiadeck/plugin-api-ts";
import { IosSimPane } from "./pages/IosSim/IosSimPane";

const DEFAULT_SESSION_ID = "default";

export function PluginIosSimulatorPanel(props: PluginRouteProps) {
  const sessionId = props.view.arg && props.view.arg.trim().length > 0 ? props.view.arg.trim() : DEFAULT_SESSION_ID;
  return (
    <IosSimPane
      sessionId={sessionId}
      onOpenSession={(targetSessionId) => {
        props.navigate({ page: "workbench", sub: "session", arg: targetSessionId });
      }}
    />
  );
}
