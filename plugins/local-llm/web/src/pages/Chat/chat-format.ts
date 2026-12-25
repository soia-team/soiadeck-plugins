import type { usePluginMessages } from "../../i18n";
import type { Caps } from "./api";

export interface MsgStats {
  ms: number;
  ttft: number | null;
  tokens: number;
  inTok?: number | null;
  outTok?: number | null;
}

export interface Msg {
  role: "user" | "assistant";
  text: string;
  createdAt?: number;
  think?: string;
  thinkMs?: number;
  done?: boolean;
  error?: string;
  stats?: MsgStats;
}

export interface Session {
  id: number;
  msgs: Msg[];
  createdAt: number;
}

export type ChatTranslate = ReturnType<typeof usePluginMessages>["t"];

export interface SessionTelemetry {
  doneTurns: Msg[];
  rates: number[];
  realTok: boolean;
  speed: { ttft: number | null; rate: number | null } | null;
  chunkRate: number | null;
  totalIn: number;
  totalOut: number;
}

export const avg = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);

export function formatMessageTime(ts?: number): string {
  if (!ts) return "";
  const d = new Date(ts);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

export function whenLabel(ts: number, t: ChatTranslate) {
  const d = new Date(ts);
  const now = new Date();
  if (d.toDateString() === now.toDateString()) {
    return Date.now() - ts < 90_000
      ? t("local-llm.chat.sessions.just-now")
      : `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }
  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return t("local-llm.chat.sessions.yesterday");
  return `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export const rateUnit = (t: ChatTranslate, realTok: boolean) =>
  realTok ? t("local-llm.chat.speed.unit-tok") : t("local-llm.chat.speed.unit-chunks");

export function sessionTitle(s: Session, t: ChatTranslate) {
  const first = s.msgs.find((m) => m.role === "user")?.text?.trim();
  if (!first) return t("local-llm.chat.sessions.untitled");
  return first.length > 22 ? first.slice(0, 22) + "…" : first;
}

export function shortModelLabel(name: string): string {
  const parts = name.split("-");
  return parts.length > 2 ? parts.slice(0, 2).join("-") : name;
}

export function computeSessionTelemetry(msgs: Msg[]): SessionTelemetry {
  const doneTurns = msgs.filter((m) => m.role === "assistant" && m.stats && !m.error);
  const rates = doneTurns.map((m) => {
    const s = m.stats!;
    const secs = s.ms / 1000;
    if (secs <= 0) return 0;
    if (s.outTok != null && s.outTok > 0) return s.outTok / secs;
    return s.tokens > 1 ? s.tokens / secs : 0;
  });
  const realTok = doneTurns.some((m) => m.stats?.outTok != null);
  const speed = doneTurns.length
    ? {
        ttft: avg(doneTurns.map((m) => m.stats!.ttft).filter((v): v is number => v != null)),
        rate: avg(rates.filter((v) => v > 0)),
      }
    : null;
  const totalSec = doneTurns.reduce((n, m) => n + (m.stats?.ms ?? 0) / 1000, 0);
  const totalChunks = doneTurns.reduce((n, m) => n + (m.stats?.tokens ?? 0), 0);
  const chunkRate = totalSec > 0 && totalChunks > 0 ? Math.round(totalChunks / totalSec) : null;
  const totalIn = doneTurns.reduce((n, m) => n + (m.stats?.inTok ?? 0), 0);
  const totalOut = doneTurns.reduce((n, m) => n + (m.stats?.outTok ?? 0), 0);
  return { doneTurns, rates, realTok, speed, chunkRate, totalIn, totalOut };
}

export function buildChatExportMarkdown({
  modelName,
  caps,
  effort,
  msgs,
  locale,
  t,
}: {
  modelName: string;
  caps: Caps | null;
  effort: string;
  msgs: Msg[];
  locale: string;
  t: ChatTranslate;
}): string {
  const head = [
    t("local-llm.chat.export.heading", { model: modelName }),
    "",
    t("local-llm.chat.export.model", { model: caps?.model ?? "—" }),
    t("local-llm.chat.export.port", { port: caps?.port ?? "—" }),
    ...(effort ? [t("local-llm.chat.export.effort", { effort })] : []),
    t("local-llm.chat.export.time", { time: new Date().toLocaleString(locale) }),
    "",
    "---",
    "",
  ].join("\n");
  const body = msgs
    .map((m) => {
      const who = m.role === "user" ? t("local-llm.chat.export.me") : t("local-llm.chat.export.model-role");
      const stat = m.stats
        ? `\n\n<sub>${[
            m.stats.ttft != null ? t("local-llm.chat.export.first-token", { ms: m.stats.ttft }) : null,
            t("local-llm.chat.export.total-time", { seconds: (m.stats.ms / 1000).toFixed(1) }),
          ]
            .filter(Boolean)
            .join(" · ")}</sub>`
        : "";
      const think = m.think
        ? `\n\n<details><summary>${t("local-llm.chat.export.think-summary")}</summary>\n\n${m.think}\n\n</details>`
        : "";
      return `${who}\n\n${m.text}${think}${stat}`;
    })
    .join("\n\n---\n\n");
  return `${head}${body}\n`;
}

export function downloadChatMarkdown(filename: string, markdown: string): void {
  const blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
