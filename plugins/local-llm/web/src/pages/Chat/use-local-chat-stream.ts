import { useCallback, useEffect, useRef, useState } from "react";
import { createChatCommand, postChatStream } from "../../api/chat";
import type { Model } from "../../types/dto";
import { fetchChatCaps, type Caps } from "./api";
import type { ChatTranslate, Msg, Session } from "./chat-format";

interface ParsedSseChunk {
  error?: string;
  usage?: { in: number | null; out: number | null };
  content?: string;
  reasoning?: string;
}

function parseSseEvent(part: string): ParsedSseChunk | null {
  const line = part.split("\n").find((l) => l.startsWith("data:"));
  if (!line) return null;
  const data = line.slice(5).trim();
  if (data === "[DONE]") return null;
  let json: {
    choices?: Array<{ delta?: { content?: string; reasoning_content?: string } }>;
    usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number };
    error?: string;
  };
  try {
    json = JSON.parse(data);
  } catch {
    return null;
  }
  if (json.error) return { error: json.error };
  const delta = json.choices?.[0]?.delta;
  const usage = json.usage
    ? { in: json.usage.prompt_tokens ?? null, out: json.usage.completion_tokens ?? null }
    : undefined;
  return {
    usage,
    content: delta?.content,
    reasoning: delta?.reasoning_content,
  };
}

function appendStreamDelta(msgs: Msg[], reasoning?: string, content?: string): Msg[] {
  if (!msgs.length) return msgs;
  const next = [...msgs];
  const last = { ...next[next.length - 1] };
  if (reasoning) last.think = (last.think ?? "") + reasoning;
  if (content) last.text += content;
  next[next.length - 1] = last;
  return next;
}

interface StreamRunParams {
  config: string;
  runtimeGeneration: string | undefined;
  effort: string;
  temp: string;
  limit: string;
  history: Msg[];
  signal: AbortSignal;
  isCurrent: () => boolean;
  t: ChatTranslate;
  onUpdate: (updater: (prev: Msg[]) => Msg[]) => void;
}

async function consumeChatStream({
  config,
  runtimeGeneration,
  effort,
  temp,
  limit,
  history,
  signal,
  isCurrent,
  t,
  onUpdate,
}: StreamRunParams): Promise<void> {
  const t0 = performance.now();
  let tokens = 0;
  let usage: { in: number | null; out: number | null } | null = null;
  let ttft: number | null = null;
  let thinkMs: number | null = null;
  const tempNum = Number(temp);
  const limitNum = Number(limit);
  let reader: ReadableStreamDefaultReader<Uint8Array> | null = null;

  try {
    const command = createChatCommand({
      model: config,
      runtimeGeneration,
      reasoningEffort: effort || undefined,
      temperature: temp.trim() && Number.isFinite(tempNum) ? tempNum : undefined,
      maxTokens: Number.isInteger(limitNum) && limitNum > 0 ? limitNum : undefined,
      messages: history.map((m) => ({ role: m.role, content: m.text })),
    });
    const stream = await postChatStream(command, signal);
    if (!isCurrent()) {
      await stream.cancel().catch(() => undefined);
      return;
    }
    reader = stream.getReader();
    const dec = new TextDecoder();
    let buf = "";

    for (;;) {
      const { done, value } = await reader.read();
      if (!isCurrent()) return;
      if (done) break;
      buf += dec.decode(value, { stream: true });

      const parts = buf.split("\n\n");
      buf = parts.pop() ?? "";
      for (const part of parts) {
        if (!isCurrent()) return;
        const parsed = parseSseEvent(part);
        if (!parsed) continue;
        if (parsed.error) throw new Error(parsed.error);
        if (parsed.usage) usage = parsed.usage;
        if (!parsed.content && !parsed.reasoning) continue;
        if (parsed.content) tokens += 1;
        if (ttft === null) ttft = Math.round(performance.now() - t0);
        if (thinkMs === null && parsed.content) thinkMs = Math.round(performance.now() - t0);
        onUpdate((prev) => appendStreamDelta(prev, parsed.reasoning, parsed.content));
      }
    }

    if (!isCurrent()) return;
    onUpdate((prev) => {
      const next = [...prev];
      const last = { ...next[next.length - 1], done: true };
      last.stats = {
        ms: Math.round(performance.now() - t0),
        ttft,
        tokens,
        inTok: usage?.in ?? null,
        outTok: usage?.out ?? null,
      };
      if (last.think) last.thinkMs = thinkMs ?? undefined;
      next[next.length - 1] = last;
      return next;
    });
  } catch (e) {
    if (!isCurrent()) return;
    const aborted = (e as Error).name === "AbortError";
    onUpdate((prev) => {
      const next = [...prev];
      const last = { ...next[next.length - 1], done: true };
      if (aborted) last.error = last.text ? t("local-llm.chat.stopped") : t("local-llm.chat.cancelled");
      else last.error = (e as Error).message;
      next[next.length - 1] = last;
      return next;
    });
  } finally {
    if (reader) {
      await reader.cancel().catch(() => undefined);
    }
  }
}

export function useLocalChatStream({
  config,
  model,
  modelRunning,
  t,
}: {
  config: string;
  model: Model | undefined;
  modelRunning: boolean;
  t: ChatTranslate;
}) {
  const [caps, setCaps] = useState<Caps | null>(null);
  const [capsErr, setCapsErr] = useState<string | null>(null);
  const [effort, setEffort] = useState<string>("");
  const [temp, setTemp] = useState<string>("");
  const [limit, setLimit] = useState<string>("2048");
  const [sessions, setSessions] = useState<Session[]>(() => [{ id: 1, msgs: [], createdAt: Date.now() }]);
  const [curId, setCurId] = useState(1);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);

  const ctrlRef = useRef<AbortController | null>(null);
  const streamSeqRef = useRef(0);
  const capsSeqRef = useRef(0);
  const streamRef = useRef<HTMLDivElement | null>(null);
  const stickRef = useRef(true);
  const nextId = useRef(2);
  const composingRef = useRef(false);

  const cur = sessions.find((s) => s.id === curId) ?? sessions[0];
  const activeSessionId = cur?.id ?? curId;
  const msgs = cur?.msgs ?? [];

  const updateSessionMsgs = useCallback((sessionId: number, updater: (prev: Msg[]) => Msg[]) => {
    setSessions((prev) => prev.map((s) => (s.id === sessionId ? { ...s, msgs: updater(s.msgs) } : s)));
  }, []);

  const clearCurrentSession = useCallback(() => {
    updateSessionMsgs(activeSessionId, () => []);
  }, [activeSessionId, updateSessionMsgs]);

  useEffect(() => {
    let alive = true;
    const seq = ++capsSeqRef.current;
    setCaps(null);
    setCapsErr(null);
    setEffort("");
    fetchChatCaps(config)
      .then((c) => {
        if (alive && capsSeqRef.current === seq) {
          setCaps(c);
          setEffort(c.caps.values?.[0] ?? "");
        }
      })
      .catch((e) => {
        if (alive && capsSeqRef.current === seq) setCapsErr((e as Error).message);
      });
    return () => {
      alive = false;
    };
  }, [config]);

  useEffect(() => {
    const el = streamRef.current;
    if (el && stickRef.current) el.scrollTop = el.scrollHeight;
  });

  const onScroll = useCallback(() => {
    const el = streamRef.current;
    if (!el) return;
    stickRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
  }, []);

  const abortActiveStream = useCallback(() => {
    streamSeqRef.current += 1;
    ctrlRef.current?.abort();
    ctrlRef.current = null;
    setBusy(false);
  }, []);

  const stop = useCallback(() => {
    const hadActive = ctrlRef.current !== null;
    abortActiveStream();
    if (hadActive) {
      updateSessionMsgs(activeSessionId, (prev) => {
        if (!prev.length) return prev;
        const last = prev[prev.length - 1];
        if (last.role !== "assistant" || last.done) return prev;
        const next = [...prev];
        next[next.length - 1] = {
          ...last,
          done: true,
          error: last.text ? t("local-llm.chat.stopped") : t("local-llm.chat.cancelled"),
        };
        return next;
      });
    }
  }, [abortActiveStream, activeSessionId, t, updateSessionMsgs]);

  // Abort in-flight streams and invalidate stale callbacks whenever the target model or runtime changes.
  useEffect(() => {
    return () => {
      abortActiveStream();
    };
  }, [abortActiveStream, config, model?.runtime_generation]);

  const selectSession = useCallback(
    (id: number) => {
      if (busy) return;
      setCurId(id);
      stickRef.current = true;
    },
    [busy],
  );

  const newSession = useCallback(() => {
    if (busy) return;
    if (msgs.length === 0) return;
    const id = nextId.current++;
    setSessions((prev) => [{ id, msgs: [], createdAt: Date.now() }, ...prev]);
    setCurId(id);
    stickRef.current = true;
  }, [busy, msgs.length]);

  const runHistoryStream = useCallback(
    async (targetSessionId: number, history: Msg[]) => {
      abortActiveStream();
      const seq = ++streamSeqRef.current;
      updateSessionMsgs(targetSessionId, () => [...history, { role: "assistant", text: "", think: "" }]);
      setBusy(true);
      stickRef.current = true;

      const ctrl = new AbortController();
      ctrlRef.current = ctrl;
      const isCurrent = () => streamSeqRef.current === seq && ctrlRef.current === ctrl && !ctrl.signal.aborted;
      try {
        await consumeChatStream({
          config,
          runtimeGeneration: model?.runtime_generation ?? undefined,
          effort,
          temp,
          limit,
          history,
          signal: ctrl.signal,
          isCurrent,
          t,
          onUpdate: (updater) => {
            if (!isCurrent()) return;
            updateSessionMsgs(targetSessionId, updater);
          },
        });
      } finally {
        if (streamSeqRef.current === seq && ctrlRef.current === ctrl) {
          ctrlRef.current = null;
          setBusy(false);
        }
      }
    },
    [abortActiveStream, config, effort, limit, model?.runtime_generation, t, temp, updateSessionMsgs],
  );

  async function send(overrideText?: string) {
    const text = (overrideText ?? input).trim();
    if (!text || busy || !modelRunning) return;
    const history = [...msgs, { role: "user" as const, text, done: true, createdAt: Date.now() }];
    if (overrideText === undefined) setInput("");
    await runHistoryStream(activeSessionId, history);
  }

  async function regenerate() {
    if (busy || !modelRunning || msgs.length === 0) return;
    const base = msgs[msgs.length - 1]?.role === "assistant" ? msgs.slice(0, -1) : msgs;
    if (!base.some((m) => m.role === "user")) return;
    await runHistoryStream(activeSessionId, base);
  }

  return {
    caps,
    capsErr,
    effort,
    setEffort,
    temp,
    setTemp,
    limit,
    setLimit,
    sessions,
    curId: activeSessionId,
    msgs,
    input,
    setInput,
    busy,
    streamRef,
    onScroll,
    onCompositionStart: () => {
      composingRef.current = true;
    },
    onCompositionEnd: () => {
      composingRef.current = false;
    },
    isComposing: () => composingRef.current,
    stop,
    send,
    regenerate,
    selectSession,
    newSession,
    clearCurrentSession,
  };
}
