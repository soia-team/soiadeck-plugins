import { apiPath } from "../../api/plugin";
import { cacheLoad } from "../../cache/host";

export interface Caps {
  config: string;
  port: number;
  model: string;
  router_port: number;
  caps: {
    template_found?: boolean;
    thinking?: boolean;
    effort?: boolean;
    values?: string[];
  };
}

export const fetchChatCaps = (config: string) =>
  cacheLoad<Caps>(["chat", "caps", config], apiPath("/chat/caps"), { model: config });
