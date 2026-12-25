import { createPluginMessages } from "@soiadeck/i18n-ts";
import { MESSAGES } from "./generated/lazy-messages.js";

export const usePluginMessages = createPluginMessages(MESSAGES);

export type PluginT = ReturnType<typeof usePluginMessages>["t"];
export { MESSAGES };
