export interface NetSample {
  ts: number;
  down_kbps: number;
  up_kbps: number;
}

export interface NetworkResponse {
  interface: string | null;
  interval: number;
  window_seconds: number;
  error: string | null;
  current: { down_kbps: number | null; up_kbps: number | null };
  series: NetSample[];
  peak_down_kbps: number | null;
  peak_up_kbps: number | null;
  avg_down_kbps: number | null;
  avg_up_kbps: number | null;
  samples: number;
  latency_ms: number | null;
  probe_age_sec: number | null;
  probe_ok: number | null;
  probe_total: number | null;
}
