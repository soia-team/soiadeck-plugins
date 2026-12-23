import type { PluginRouteProps } from "@soiadeck/plugin-api-ts";
import { bindPluginCache } from "./cache/host";
import { Network } from "./pages/Network/Network";

export function PluginNetworkPage(props: PluginRouteProps) {

  bindPluginCache(props.host.cache);
  return <Network />;
}
