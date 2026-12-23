import { translatePlugin } from "@soiadeck/i18n-ts/catalog";
import { MESSAGES } from "../i18n/index.js";
import { ApiError, describeError } from "@soiadeck/client-sdk-ts";
import { apiPath } from "./plugin";

const currentLocale = () => (typeof document !== "undefined" && document.documentElement.lang) || "en-US";

export interface ChatMessage {
  role: "system" | "user" | "assistant";
  content: string;
}

export interface ChatCommand {
  model: string;
  stream: true;
  client_message_id: string;
  runtime_generation: string;
  reasoning_effort?: string;
  temperature?: number;
  max_tokens?: number;
  messages: ChatMessage[];
}

export interface ChatCommandInput {
  model: string;
  runtimeGeneration: string | null | undefined;
  reasoningEffort?: string;
  temperature?: number;
  maxTokens?: number;
  messages: ChatMessage[];
}

/** One stable identity per logical send. The prefix keeps it distinct from Turn IDs. */
export const freshChatClientMessageId = () => `cm_${crypto.randomUUID().replaceAll("-", "").toLowerCase()}`;

/** Build the exact wire command once, before the request starts. */
export function createChatCommand(input: ChatCommandInput): ChatCommand {
  if (!input.runtimeGeneration) {
    throw new ApiError(translatePlugin(MESSAGES, "local-llm.chat.error.runtime-generation", currentLocale()));
  }
  return {
    model: input.model,
    stream: true,
    client_message_id: freshChatClientMessageId(),
    runtime_generation: input.runtimeGeneration,
    reasoning_effort: input.reasoningEffort,
    temperature: input.temperature,
    max_tokens: input.maxTokens,
    messages: input.messages,
  };
}

function bodyDetail(body: unknown): string | undefined {
  const detail = (body as { detail?: unknown } | null)?.detail;
  return typeof detail === "string" && detail ? detail : undefined;
}

async function responseError(res: Response, fallback: string): Promise<ApiError> {
  let body: unknown;
  try {
    body = await res.json();
  } catch {
    return new ApiError(fallback, res.status);
  }
  const parsed = describeError(body, bodyDetail(body) ?? fallback);
  return new ApiError(parsed.message, res.status, parsed.code, parsed.details);
}

/** POST a chat command and admit only a real SSE body to the page-level stream reducer. */
export async function postChatStream(command: ChatCommand, signal: AbortSignal): Promise<ReadableStream<Uint8Array>> {
  const res = await fetch(apiPath("/chat"), {
    method: "POST",
    signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(command),
  });
  if (!res.ok) throw await responseError(res, `HTTP ${res.status}`);
  if (!res.body) {
    throw new ApiError(translatePlugin(MESSAGES, "local-llm.chat.error.no-stream", currentLocale()), res.status);
  }
  if (!res.headers.get("content-type")?.includes("event-stream")) {
    throw await responseError(res, translatePlugin(MESSAGES, "local-llm.chat.error.no-stream", currentLocale()));
  }
  return res.body;
}
