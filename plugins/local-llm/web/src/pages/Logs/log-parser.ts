import { redactDisplayText, stripControlChars } from "@soiadeck/redaction-ts";
import type {
  LogAroundLine,
  LogDetailCorrelation,
  LogDetailField,
  LogHistogramBucket,
  LogLevel,
  LogLine,
} from "@soiadeck/ui-system-ts";
import { usePluginMessages } from "../../i18n";
import type { MessageKey } from "../../i18n/generated/messages.js";

export type TFunction = ReturnType<typeof usePluginMessages>["t"];
export type LogTimeRange = "15m" | "1h" | "6h" | "all";
export type LogViewMode = "list" | "stats";

export interface LogSearchOptions {
  caseSensitive: boolean;
  wholeWord: boolean;
  useRegex: boolean;
}

export interface ParsedLogEntry {
  id: number;
  raw: string;
  fileName: string;
  ts: string;
  ms: string;
  epochMs: number;
  cls: string;
  viewerLevel: LogLevel;
  levelWord?: string;
  levelHint?: string;
  src: string;
  status?: string;
  durationMs?: number;
  requestId?: string;
  sessionId?: string;
  turnId?: string;
  text: string;
  patternId: string;
  patternTemplate: string;
}

export interface LogPatternStat {
  id: string;
  template: string;
  count: number;
  level: LogLevel;
  src: string;
  lastTs: string;
  spark: number[];
}

export interface LogKpiItem {
  id: string;
  labelKey: MessageKey;
  value: string;
  sub: string;
  tone?: "bad" | "warn" | "neutral";
}

export interface QueryToken {
  raw: string;
  neg: boolean;
  key?: "level" | "src" | "status" | "pattern";
  val?: string;
  text?: string;
}

export interface SessionStats {
  requests: number;
  fail: number;
  unknown: number;
  tok: number | null;
  secs: number | null;
  accept: number | null;
  tokN: number;
  secN: number;
  accN: number;
}

export interface ParsedLine {
  t: string;
  lv: string;
  m: string;
}

const LEVELS = [
  { re: /\b(CRITICAL|FATAL)\b/i, cls: "crit" },
  { re: /\b(ERROR|Traceback|Exception)\b/i, cls: "err" },
  { re: /\b(WARN|WARNING)\b/i, cls: "warn" },
  { re: /\b(INFO)\b/i, cls: "info" },
  { re: /\b(DEBUG|TRACE)\b/i, cls: "debug" },
] as const;

const HTTP_LINE = /"(?:GET|POST|PUT|DELETE|HEAD|OPTIONS|PATCH)\s+\S+[^"]*"\s+(\d{3})/;
const TRACE_LINE = /^\s+(File "|\s*raise )|^\s*\w+(Error|Exception|Warning):/;
const METRIC_LINE = /decode\s+[\d.]+\s*tok\/s|\|\s*[\d.]+s\s*\|/;
const ENGINE_LINE = /^\s*(?:\d{4}-\d{2}-\d{2}[ T])?\d{2}:\d{2}:\d{2}[.,\d]*\s*\[[\w.+-]+\]/;

const SHAPES = {
  http: /"(GET|POST|PUT|DELETE)\s+(\S+)[^"]*"\s+(\d{3})/,
  tok: /decode\s+([\d.]+)\s*tok\/s/,
  secs: /\|\s*([\d.]+)s\s*\|/,
  accept: /([\d.]+)%\s*accepted/,
} as const;

const TS_RE = /^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})|\[\d{2}\/\w{3}\/\d{4}[: ](\d{2}:\d{2}:\d{2})/;
const FULL_TS_RE = /^\s*(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:[.,](\d{1,3}))?(?:Z|[+-]\d{2}:?\d{2})?\s*/;
const TS_HEAD = /^\s*(?:\d{4}-\d{2}-\d{2}[ T])?(\d{2}:\d{2}:\d{2}(?:[.,]\d{1,3})?)(?:Z|[+-]\d{2}:?\d{2})?\s*[-\s]/;
const TS_HTTPD = /^\S+ \S+ \S+ \[\d{1,2}\/\w{3}\/\d{4}[: ](\d{2}:\d{2}:\d{2})[^\]]*\]\s*/;
const LV_WORD = /^[-\s]*\b(ERROR|CRITICAL|FATAL|WARNING|WARN|INFO|DEBUG|TRACE)\b\s*[-:]?\s*/i;
const LOGGER_TAG_RE = /^\[([A-Za-z0-9_.:-]+)\](?:\s+\[[^\]]+\])?\s*/;
const HTTP_STATUS_MS_RE = /\b(?:GET|POST|PUT|DELETE|HEAD|OPTIONS|PATCH)\s+(\S+)\s+(\d{3})(?:\s+(\d+)ms)?/;
const QUOTED_HTTP_RE = /"(GET|POST|PUT|DELETE|HEAD|OPTIONS|PATCH)\s+(\S+)[^"]*"\s+(\d{3})/;
const REQ_ID_RE = /\brequest_id=([A-Za-z0-9_.-]+)|\b(req_[A-Za-z0-9_.-]+)\b/;
const SES_ID_RE = /\bsession_id=([A-Za-z0-9_.-]+)|\b(s-[0-9a-fA-F]{16,32}|ses_[A-Za-z0-9_.-]+)\b/;
const TURN_ID_RE = /\bturn_id=([A-Za-z0-9_.-]+)|\b(turn_[A-Za-z0-9_.-]+)\b/;

const HISTOGRAM_BUCKETS = 120;
const RANGE_MS: Record<Exclude<LogTimeRange, "all">, number> = {
  "15m": 15 * 60 * 1000,
  "1h": 60 * 60 * 1000,
  "6h": 6 * 60 * 60 * 1000,
};

const LEVEL_RANK: Record<LogLevel, number> = {
  critical: 4,
  error: 3,
  warn: 2,
  info: 1,
  debug: 0,
};

export const LEVEL_BARS: Array<[string, MessageKey, string, MessageKey]> = [
  ["err", "local-llm.logs.level.err", "var(--color-error)", "local-llm.logs.reason.err"],
  ["warn", "local-llm.logs.level.warn", "var(--color-warning)", "local-llm.logs.reason.warn"],
  ["info", "local-llm.logs.level.info", "var(--color-accent)", "local-llm.logs.reason.info"],
  ["debug", "local-llm.logs.level.debug", "var(--color-icon-purple)", "local-llm.logs.reason.debug"],
  ["plain", "local-llm.logs.level.plain", "var(--color-text-disabled)", "local-llm.logs.reason.plain"],
];

const VIEWER_LEVEL: Record<string, LogLevel> = {
  crit: "critical",
  err: "error",
  warn: "warn",
  info: "info",
  debug: "debug",
  plain: "info",
};

const WORD_LEVEL: Record<string, LogLevel> = {
  CRITICAL: "critical",
  FATAL: "critical",
  ERROR: "error",
  WARN: "warn",
  WARNING: "warn",
  INFO: "info",
  DEBUG: "debug",
  TRACE: "debug",
};

const WHY_SRC: Record<string, MessageKey> = {
  trace: "local-llm.logs.reason.inferred-trace",
  engine: "local-llm.logs.reason.inferred-engine",
};

export function sanitizeDisplayText(raw: string): string {
  return redactDisplayText(raw);
}

export function sanitizeExportContent(lines: readonly string[]): string {
  return lines.map((line) => sanitizeDisplayText(stripControlChars(line, true))).join("\n");
}

export function readSession(rows: readonly string[]): SessionStats {
  let requests = 0;
  let fail = 0;
  let unknown = 0;
  const toks: number[] = [];
  const secs: number[] = [];
  const acc: number[] = [];
  for (const l of rows) {
    let hit = false;
    const h = SHAPES.http.exec(l);
    if (h) {
      hit = true;
      requests += 1;
      if (Number(h[3]) >= 400) fail += 1;
    }
    const t = SHAPES.tok.exec(l);
    if (t) {
      hit = true;
      toks.push(Number(t[1]));
    }
    const sc = SHAPES.secs.exec(l);
    if (sc) {
      hit = true;
      secs.push(Number(sc[1]));
    }
    const a = SHAPES.accept.exec(l);
    if (a) {
      hit = true;
      acc.push(Number(a[1]));
    }
    if (!hit && !levelOf(l) && !TS_RE.test(l)) unknown += 1;
  }
  const avg = (xs: number[]) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : null);
  return {
    requests,
    fail,
    unknown,
    tok: avg(toks),
    secs: avg(secs),
    accept: avg(acc),
    tokN: toks.length,
    secN: secs.length,
    accN: acc.length,
  };
}

export function levelInfo(line: string): { cls: string; src: string } {
  const word = LEVELS.find((l) => l.re.test(line));
  if (word) return { cls: word.cls === "crit" ? "err" : word.cls, src: "word" };
  const h = HTTP_LINE.exec(line);
  if (h) {
    const code = Number(h[1]);
    return { cls: code >= 500 ? "err" : code >= 400 ? "warn" : "info", src: `http${code}` };
  }
  if (TRACE_LINE.test(line)) return { cls: "err", src: "trace" };
  if (METRIC_LINE.test(line) || ENGINE_LINE.test(line)) return { cls: "info", src: "engine" };
  return { cls: "", src: "" };
}

export const levelOf = (line: string): string => levelInfo(line).cls;

export const whyInferred = (src: string, t: TFunction): string =>
  src.startsWith("http")
    ? t("local-llm.logs.reason.inferred-http", { code: src.slice(4) })
    : WHY_SRC[src]
      ? t(WHY_SRC[src])
      : "";

export const whyOf = (k: string, t: TFunction): string => {
  const key = LEVEL_BARS.find(([id]) => id === k)?.[3];
  return key ? t(key) : "";
};

export const stamp = (ts: number): string => {
  const d = new Date(ts * 1000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
};

export const pct = (n: number, total: number): string =>
  total > 0 ? `${((n / total) * 100).toFixed(n / total < 0.1 ? 1 : 0)}%` : "–";

export function parseLine(raw: string): ParsedLine {
  let rest = raw;
  let t = "";
  const httpd = TS_HTTPD.exec(rest);
  if (httpd) {
    t = httpd[1];
    rest = rest.slice(httpd[0].length);
  } else {
    const head = TS_HEAD.exec(rest);
    if (head) {
      t = head[1];
      rest = rest.slice(head[0].length);
    }
  }
  let lv = "";
  const w = LV_WORD.exec(rest);
  if (w) {
    lv = w[1].toUpperCase();
    rest = rest.slice(w[0].length);
  }
  return { t, lv, m: rest };
}

function fnv1a(text: string): string {
  let h = 2166136261;
  for (let i = 0; i < text.length; i += 1) {
    h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  }
  return (h >>> 0).toString(16).padStart(8, "0");
}

function patternOf(msg: string): { id: string; tpl: string } {
  const tpl = msg
    .replace(/\b(?:req|ses|turn)_[A-Za-z0-9_.-]+/g, (m) => `${m.split("_")[0]}_*`)
    .replace(/\bs-[0-9a-fA-F]{16,32}\b/g, "s-*")
    .replace(/^(GET|POST|PUT|DELETE) (\S+) (\d{3}) /, "$1 $2 S$3S ")
    .replace(/(?<![\w./])\d+(\.\d+)?/g, "#")
    .replace(/S(\d{3})S/, "$1");
  return { id: (fnv1a(tpl) + fnv1a(`${tpl}#`).slice(0, 4)).slice(0, 8), tpl };
}

function parseEpochMs(raw: string, fallbackMs: number): { epochMs: number; ts: string; ms: string } {
  const full = FULL_TS_RE.exec(raw);
  if (full) {
    const msStr = (full[3] ?? "000").padEnd(3, "0").slice(0, 3);
    const parsed = Date.parse(`${full[1]}T${full[2]}.${msStr}`);
    if (!Number.isNaN(parsed)) {
      return { epochMs: parsed, ts: `${full[2]}.${msStr}`, ms: msStr };
    }
  }
  const line = parseLine(raw);
  if (line.t) {
    const [hms, rawMs = "000"] = line.t.split(/[.,]/);
    const msStr = rawMs.padEnd(3, "0").slice(0, 3);
    return { epochMs: fallbackMs, ts: `${hms}.${msStr}`, ms: msStr };
  }
  const d = new Date(fallbackMs);
  const pad = (n: number, w = 2) => String(n).padStart(w, "0");
  return {
    epochMs: fallbackMs,
    ts: `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`,
    ms: pad(d.getMilliseconds(), 3),
  };
}

function inferSource(body: string, fileName: string): { src: string; cleanBody: string } {
  const tag = LOGGER_TAG_RE.exec(body);
  if (tag) {
    const short = tag[1].split(".").pop() || tag[1];
    return { src: short, cleanBody: body.slice(tag[0].length) };
  }
  if (/GET|POST|PUT|DELETE|\/v1\//.test(body)) return { src: "http", cleanBody: body };
  if (/draft|speculative/i.test(body)) return { src: "draft", cleanBody: body };
  if (/kv|cache/i.test(body)) return { src: "kv_cache", cleanBody: body };
  if (/metal|oom|buffer/i.test(body)) return { src: "metal", cleanBody: body };
  if (/router|gateway/i.test(body)) return { src: "router", cleanBody: body };
  if (/batch|prefill|decode|tok\/s/i.test(body)) return { src: "scheduler", cleanBody: body };
  const fileBase = fileName.replace(/\.log.*$/, "").replace(/^serve_/, "");
  return { src: fileBase || "engine", cleanBody: body };
}

export function parseLogEntries(
  rawLines: readonly string[],
  fileName: string,
  mtimeSeconds: number | null,
  t: TFunction,
): ParsedLogEntry[] {
  const anchorMs = mtimeSeconds ? mtimeSeconds * 1000 : Date.now();
  const total = rawLines.length;
  return rawLines.map((raw, index) => {
    const fallbackMs = anchorMs - (total - 1 - index) * 1000;
    const { epochMs, ts, ms } = parseEpochMs(raw, fallbackMs);
    const parsed = parseLine(raw);
    const info = levelInfo(raw);
    const viewerLevel: LogLevel =
      (parsed.lv && WORD_LEVEL[parsed.lv]) || (LEVELS[0].re.test(raw) ? "critical" : VIEWER_LEVEL[info.cls || "plain"]);
    const rawBody = parsed.t ? parsed.m : raw;
    const { src, cleanBody } = inferSource(rawBody, fileName);
    const httpMatch = HTTP_STATUS_MS_RE.exec(cleanBody) || QUOTED_HTTP_RE.exec(cleanBody);
    const msMatch = /\b(\d+)ms\b/.exec(cleanBody);
    const reqMatch = REQ_ID_RE.exec(raw);
    const sesMatch = SES_ID_RE.exec(raw);
    const turnMatch = TURN_ID_RE.exec(raw);
    const pat = patternOf(cleanBody);
    const hint = parsed.lv ? "" : whyInferred(info.src, t);

    return {
      id: index,
      raw,
      fileName,
      ts: parsed.t ? ts : "",
      ms,
      epochMs,
      cls: info.cls || "plain",
      viewerLevel,
      levelWord: parsed.lv || undefined,
      levelHint: hint || undefined,
      src,
      status: httpMatch ? (httpMatch[3] ?? httpMatch[2]) : undefined,
      durationMs: msMatch ? Number(msMatch[1]) : undefined,
      requestId: reqMatch?.[1] || reqMatch?.[2],
      sessionId: sesMatch?.[1] || sesMatch?.[2],
      turnId: turnMatch?.[1] || turnMatch?.[2],
      text: sanitizeDisplayText(cleanBody || raw),
      patternId: pat.id,
      patternTemplate: pat.tpl,
    };
  });
}

export function parseExplorerQuery(query: string): QueryToken[] {
  const toks = query.match(/-?"[^"]*"?|\S+/g) || [];
  const keyRe = /^(level|lv|src|source|status|pattern):(.*)$/i;
  return toks.map((raw) => {
    const neg = raw.startsWith("-") && raw.length > 1;
    const body = neg ? raw.slice(1) : raw;
    const kv = keyRe.exec(body);
    if (kv) {
      const k = kv[1]
        .toLowerCase()
        .replace(/^lv$/, "level")
        .replace(/^source$/, "src") as QueryToken["key"];
      return { raw, neg, key: k, val: kv[2] };
    }
    return { raw, neg, text: body.replace(/^"|"$/g, "") };
  });
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function matchFreeText(haystack: string, needle: string, opts: LogSearchOptions): { ok: boolean; error?: string } {
  if (!needle) return { ok: true };
  if (opts.useRegex) {
    try {
      const flags = opts.caseSensitive ? "" : "i";
      const re = new RegExp(opts.wholeWord ? `\\b(?:${needle})\\b` : needle, flags);
      return { ok: re.test(haystack) };
    } catch (err) {
      return { ok: false, error: (err as Error).message };
    }
  }
  if (opts.wholeWord) {
    const flags = opts.caseSensitive ? "" : "i";
    const re = new RegExp(`\\b${escapeRegExp(needle)}\\b`, flags);
    return { ok: re.test(haystack) };
  }
  if (opts.caseSensitive) return { ok: haystack.includes(needle) };
  return { ok: haystack.toLowerCase().includes(needle.toLowerCase()) };
}

export function filterEntriesByQuery(
  entries: readonly ParsedLogEntry[],
  query: string,
  opts: LogSearchOptions,
): { entries: ParsedLogEntry[]; regexError: string | null; terms: string[] } {
  const tokens = parseExplorerQuery(query);
  const terms = tokens.filter((t) => !t.key && !t.neg && t.text).map((t) => t.text as string);
  if (tokens.length === 0) {
    return { entries: [...entries], regexError: null, terms };
  }
  let regexError: string | null = null;
  const out = entries.filter((entry) => {
    for (const tok of tokens) {
      let ok = true;
      if (tok.key === "level") {
        const want = (tok.val ?? "").toLowerCase().split(",").filter(Boolean);
        const lvName = entry.viewerLevel === "warn" ? "warning" : entry.viewerLevel;
        ok =
          want.length === 0 ||
          want.some((v) => lvName.startsWith(v) || entry.viewerLevel.startsWith(v) || entry.cls === v);
      } else if (tok.key === "src") {
        ok = !tok.val || entry.src.toLowerCase().includes(tok.val.toLowerCase());
      } else if (tok.key === "status") {
        const st = entry.status ?? "";
        ok = !tok.val || (Boolean(st) && (/x/i.test(tok.val) ? st[0] === tok.val[0] : st === tok.val));
      } else if (tok.key === "pattern") {
        ok = !tok.val || entry.patternId.startsWith(tok.val);
      } else if (tok.text) {
        const res = matchFreeText(`${entry.src} ${entry.text}`, tok.text, opts);
        if (res.error && !regexError) regexError = res.error;
        ok = res.ok;
      }
      if (tok.neg ? ok : !ok) return false;
    }
    return true;
  });
  return { entries: out, regexError, terms };
}

export function filterEntriesByRange(entries: readonly ParsedLogEntry[], range: LogTimeRange): ParsedLogEntry[] {
  if (range === "all" || entries.length === 0) return [...entries];
  const tend = entries[entries.length - 1].epochMs;
  const t0 = tend - RANGE_MS[range];
  return entries.filter((e) => e.epochMs >= t0);
}

export function buildHistogramBuckets(
  entries: readonly ParsedLogEntry[],
  bucketCount: number = HISTOGRAM_BUCKETS,
): LogHistogramBucket[] {
  if (entries.length === 0) return [];
  let minT = entries[0].epochMs;
  let maxT = entries[0].epochMs;
  for (const e of entries) {
    if (e.epochMs < minT) minT = e.epochMs;
    if (e.epochMs > maxT) maxT = e.epochMs;
  }
  const span = Math.max(1000, maxT - minT);
  const step = span / bucketCount;
  const buckets: LogHistogramBucket[] = Array.from({ length: bucketCount }, (_, i) => ({
    start: minT + i * step,
    end: minT + (i + 1) * step,
    counts: { critical: 0, error: 0, warn: 0, info: 0, debug: 0 },
  }));
  for (const e of entries) {
    const idx = Math.min(bucketCount - 1, Math.max(0, Math.floor((e.epochMs - minT) / step)));
    const counts = buckets[idx].counts;
    counts[e.viewerLevel] = (counts[e.viewerLevel] ?? 0) + 1;
  }
  return buckets;
}

export function toLogViewerLines(entries: readonly ParsedLogEntry[]): LogLine[] {
  return entries.map((e) => ({
    id: e.id,
    ts: e.ts || undefined,
    level: e.viewerLevel,
    levelWord: e.levelWord,
    levelHint: e.levelHint,
    source: e.src,
    hosts: e.fileName || undefined,
    requestId: e.requestId,
    text: e.text,
  }));
}

export function buildPatternStats(entries: readonly ParsedLogEntry[]): LogPatternStat[] {
  if (entries.length === 0) return [];
  let minT = entries[0].epochMs;
  let maxT = entries[0].epochMs;
  for (const e of entries) {
    if (e.epochMs < minT) minT = e.epochMs;
    if (e.epochMs > maxT) maxT = e.epochMs;
  }
  const span = Math.max(1, maxT - minT);
  const map = new Map<string, LogPatternStat>();
  for (const e of entries) {
    let cur = map.get(e.patternId);
    if (!cur) {
      cur = {
        id: e.patternId,
        template: e.patternTemplate,
        count: 0,
        level: e.viewerLevel,
        src: e.src,
        lastTs: e.ts || "—",
        spark: Array<number>(24).fill(0),
      };
      map.set(e.patternId, cur);
    }
    cur.count += 1;
    const bin = Math.min(23, Math.max(0, Math.floor(((e.epochMs - minT) / span) * 24)));
    cur.spark[bin] += 1;
    if (LEVEL_RANK[e.viewerLevel] > LEVEL_RANK[cur.level]) cur.level = e.viewerLevel;
    if (e.ts) cur.lastTs = e.ts;
  }
  return [...map.values()].sort(
    (a, b) => Number(LEVEL_RANK[b.level] >= 3) - Number(LEVEL_RANK[a.level] >= 3) || b.count - a.count,
  );
}

export function buildLogKpis(entries: readonly ParsedLogEntry[], patterns: readonly LogPatternStat[]): LogKpiItem[] {
  const durations: number[] = [];
  let reqs = 0;
  let err5xx = 0;
  for (const e of entries) {
    if (e.status) {
      reqs += 1;
      if (e.status.startsWith("5")) err5xx += 1;
    }
    if (e.durationMs !== undefined) durations.push(e.durationMs);
  }
  durations.sort((a, b) => a - b);
  const p50 = durations[Math.floor(durations.length * 0.5)] ?? 0;
  const p95 = durations[Math.floor(durations.length * 0.95)] ?? 0;
  return [
    { id: "reqs", labelKey: "local-llm.logs.kpi.requests", value: reqs.toLocaleString(), sub: "" },
    {
      id: "err5xx",
      labelKey: "local-llm.logs.kpi.errors5xx",
      value: err5xx.toLocaleString(),
      sub: reqs > 0 ? `${((err5xx / reqs) * 100).toFixed(2)}%` : "—",
      tone: err5xx > 0 ? "bad" : "neutral",
    },
    { id: "p50", labelKey: "local-llm.logs.kpi.p50", value: `${(p50 / 1000).toFixed(1)} s`, sub: "" },
    {
      id: "p95",
      labelKey: "local-llm.logs.kpi.p95",
      value: `${(p95 / 1000).toFixed(1)} s`,
      sub: "",
      tone: p95 > 4000 ? "warn" : "neutral",
    },
    { id: "patterns", labelKey: "local-llm.logs.kpi.patterns", value: String(patterns.length), sub: "" },
  ];
}

export function buildDetailFields(entry: ParsedLogEntry, fileName: string): LogDetailField[] {
  const severityTone =
    entry.viewerLevel === "error" || entry.viewerLevel === "critical"
      ? "bad"
      : entry.viewerLevel === "warn"
        ? "warn"
        : "muted";
  return [
    { key: "time", value: entry.ts || "—" },
    { key: "service", value: entry.src },
    { key: "severity", value: entry.levelWord ?? entry.viewerLevel.toUpperCase(), tone: severityTone },
    { key: "file", value: fileName || "—", comment: `#${entry.id + 1}` },
    { key: "pattern", value: entry.patternId },
  ];
}

export function buildDetailAttributes(entry: ParsedLogEntry): LogDetailField[] {
  const attrs: LogDetailField[] = [];
  if (entry.durationMs !== undefined) {
    attrs.push({
      key: "duration_ms",
      value: String(entry.durationMs),
      comment: entry.durationMs >= 1000 ? `${(entry.durationMs / 1000).toFixed(1)} s` : undefined,
      tone: entry.durationMs >= 5000 ? "bad" : undefined,
    });
  }
  if (entry.status) {
    attrs.push({
      key: "http.status_code",
      value: entry.status,
      tone: entry.status.startsWith("5") ? "bad" : entry.status.startsWith("4") ? "warn" : undefined,
    });
  }
  const tokMatch = /\bdecode\s+([\d.]+)\s*tok\/s\b/.exec(entry.text);
  if (tokMatch) attrs.push({ key: "decode.tok_s", value: tokMatch[1] });
  const prefillMatch = /\bprefill=(\d+)\b/.exec(entry.text);
  if (prefillMatch) attrs.push({ key: "prompt_tokens", value: prefillMatch[1] });
  return attrs;
}

export function buildDetailCorrelations(
  entry: ParsedLogEntry,
  onSelect: (value: string) => void,
): LogDetailCorrelation[] {
  return [
    { key: "request_id", value: entry.requestId ?? null, onSelect },
    { key: "session_id", value: entry.sessionId ?? null, onSelect },
    { key: "turn_id", value: entry.turnId ?? null, onSelect },
  ];
}

export function buildDetailResources(model: string | undefined, fileName: string): LogDetailField[] {
  return [
    { key: "service.name", value: '"local-llm"' },
    { key: "model", value: model ? `"${sanitizeDisplayText(model)}"` : '"local"' },
    { key: "log.file", value: `"${fileName || "-"}"` },
  ];
}

export function buildAroundLines(allEntries: readonly ParsedLogEntry[], targetId: number): LogAroundLine[] {
  const idx = allEntries.findIndex((e) => e.id === targetId);
  if (idx < 0) return [];
  const start = Math.max(0, idx - 8);
  const end = Math.min(allEntries.length, idx + 9);
  return allEntries.slice(start, end).map((e) => ({
    id: e.id,
    ts: e.ts || `#${e.id + 1}`,
    level: e.viewerLevel,
    text: e.text,
  }));
}

export function countLevels(lines: readonly string[]): Record<string, number> {
  const c: Record<string, number> = { err: 0, warn: 0, info: 0, debug: 0, plain: 0 };
  for (const l of lines) c[levelOf(l) || "plain"] += 1;
  return c;
}

export function filterLogLines(content: string, query: string): string[] {
  const all = content ? content.split("\n") : [];
  const kw = query.trim().toLocaleLowerCase("zh-CN");
  return kw ? all.filter((l) => l.toLocaleLowerCase("zh-CN").includes(kw)) : all;
}

export function buildLogViewerLines(rows: readonly string[], t: TFunction): LogLine[] {
  return rows.map((raw, index) => {
    const parsed = parseLine(raw);
    const info = levelInfo(raw);
    const hint = parsed.lv ? "" : whyInferred(info.src, t);
    return {
      id: index,
      ts: parsed.t || undefined,
      level: (parsed.lv && WORD_LEVEL[parsed.lv]) || VIEWER_LEVEL[info.cls],
      levelWord: parsed.lv || undefined,
      levelHint: hint || undefined,
      text: sanitizeDisplayText(parsed.t ? parsed.m : raw),
    };
  });
}

export function findFirstTimestamp(lines: readonly string[]): string {
  for (const line of lines) {
    const t = parseLine(line).t;
    if (t) return t;
  }
  return "";
}
