import { createPluginMessages } from "@soiadeck/i18n-ts";
// The page is one self-contained file, so every locale ships in it rather than loading on demand.
import { MESSAGES } from "./generated/messages.js";

export const usePluginMessages = createPluginMessages(MESSAGES);
export { MESSAGES };
