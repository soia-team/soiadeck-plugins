import type { PluginDataRefresher } from "@soiadeck/plugin-api-ts";
import {
  bindPluginCache,
  cancelModelsRefresh,
  refreshModels,
  subscribeModelsViewers,
  modelsViewerCount,
} from "./state/store";

export const dataRefresher: PluginDataRefresher = {
  refresh: () => refreshModels(),
  cancel: cancelModelsRefresh,
  viewerCount: modelsViewerCount,
  subscribeViewers: subscribeModelsViewers,
  bindCache: bindPluginCache,
};
