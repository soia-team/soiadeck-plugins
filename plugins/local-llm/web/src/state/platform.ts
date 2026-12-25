import type { PluginPlatformPort } from "@soiadeck/plugin-api-ts";

let platformPort: PluginPlatformPort | null = null;

export function bindPlatform(port: PluginPlatformPort | null): void {
  platformPort = port;
}

export function platform(): PluginPlatformPort {
  if (!platformPort) {
    throw new Error("Plugin host platform port is not injected before use");
  }
  return platformPort;
}
