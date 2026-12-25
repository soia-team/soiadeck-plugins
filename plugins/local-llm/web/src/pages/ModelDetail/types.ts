export interface ModelHistPoint {
  ts: number;
  rss_avg: number;
  rss_peak: number;
  cpu_avg: number;
  cpu_peak: number;
  gpu_avg?: number | null;
  gpu_peak?: number | null;
  n: number;
}

export interface ModelGpuPoint {
  ts: number;
  gpu_avg: number | null;
  gpu_peak: number | null;
  n: number;
}

export interface ModelTokPoint {
  ts: number;
  tok_s: number;
  ttft_ms?: number | null;
  latency_ms?: number | null;
  ok: boolean;
}

export interface ModelHistorySession {
  id: number;
  config: string | null;
  port: number | null;
  engine: string | null;
  pid: number | null;
  started_at: number | null;
  ended_at: number | null;
  running?: boolean | null;
  duration_s?: number | null;
  peak_rss_mb?: number | null;
}

export interface ModelHistoryTest {
  ts: number;
  config: string | null;
  port: number | null;
  ok: number;
  latency_ms: number | null;
  ttft_ms: number | null;
  tok_s: number | null;
  completion_tokens: number | null;
  error?: string | null;
}

export interface DailyCell {
  day: number;
  ran_s: number;
  tests: number;
  fail: number;
  slow: number;
  level: "ok" | "warn" | "bad" | "none" | "untested";
}

export interface ModelEvent {
  ts: number;
  kind: string;
  level: "ok" | "warn" | "bad" | "idle";
  name: string;
  note: string;
}

export interface ModelHistoryData {
  model: string;
  hours: number;
  bucket_seconds: number;
  from_ts: number;
  to_ts: number;
  retention_days: number;
  window_runtime_s: number | null;
  points: ModelHistPoint[];
  gpu_series?: ModelGpuPoint[];
  sessions: ModelHistorySession[];
  tests: ModelHistoryTest[];
  tok_series?: ModelTokPoint[];
  daily: DailyCell[];
  events: ModelEvent[];
  test_stats: {
    count: number;
    ok: number;
    avg_ttft_ms: number | null;
    avg_latency_ms: number | null;
    avg_tok_s: number | null;
  };
}

export interface ModelHistoryUnavailable {
  error: string;
}

export type ModelHistoryResponse = ModelHistoryData | ModelHistoryUnavailable;
