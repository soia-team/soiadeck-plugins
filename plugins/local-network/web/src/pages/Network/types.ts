export interface NetworkHistPoint {
  ts: number;
  down_avg: number;
  down_peak: number;
  up_avg: number;
  up_peak: number;
  n: number;
}

export interface NetworkHistoryResponse {
  hours: number;
  bucket_seconds: number;
  from_ts: number;
  oldest_ts: number | null;
  collected_since: number | null;
  points: NetworkHistPoint[];
  samples: number;
  peak_down_kbps: number | null;
  avg_down_kbps: number | null;
  peak_up_kbps: number | null;
  avg_up_kbps: number | null;
  probe_total: number;
  probe_fail_total: number;
  probe_failures: Array<{
    ts: number;
    target: string;
    url: string;
    ms: number | null;
    http_status: number | null;
    error: string | null;
  }>;
  interfaces: Array<{ iface: string; samples: number; first_ts: number; last_ts: number }>;

  latency_points: Array<{ ts: number; ms_avg: number; ms_peak: number; n: number }>;
  latency_avg_ms: number | null;
  latency_min_ms: number | null;
  latency_max_ms: number | null;

  latency_jitter_ms: number | null;
  latency_samples: number;
  retention_days: number;
}

export interface NetAppBucket {
  bytes_in: number;
  bytes_out: number;
  apps: number;
}

export interface NetAppRow {
  app: string;
  product: string | null;
  ifaces: string[];
  link: "wan" | "proxy" | "local" | "lan" | "other";
  wan_in: number;
  wan_out: number;
  wan_total: number;
  proxy_in?: number;
  proxy_out?: number;
  proxy_total?: number;
  local_in: number;
  local_out: number;
  local_total: number;
  lan_in: number;
  lan_out: number;
  other_in: number;
  other_out: number;

  cn_total: number;
  ov_total: number;
  region_unknown: number;

  regions: Array<{ iso: string; name: string; bytes: number }>;

  share: number;
}

export interface NetAppsResponse {
  day: string;
  since: number;
  samples: number;
  interval: number;
  last_cost_ms: number | null;
  error: string | null;
  totals: Record<string, NetAppBucket>;
  wan_total: number;
  proxy_total?: number;
  proxy_cidrs?: string[];
  ifaces: Array<{ iface: string; wan_bytes: number }>;
  apps: NetAppRow[];
  app_count: number;
  truncated: number;
  legend: Record<string, { label: string; desc: string }>;
  region_legend: Record<string, { label: string; desc: string }>;
  region_totals: { cn: number; ov: number; unknown: number };
  regions: Array<{ iso: string; name: string; bytes: number }>;

  geoip: {
    ready: boolean;
    error: string | null;
    path?: string;
    database_type?: string;
    build_epoch?: number | null;
  };
  geo_note: string;
  geo_note_code?: string;
  db: boolean;
}

export interface NetAppHistory {
  days: Array<{
    day: string;
    wan_in: number;
    wan_out: number;
    wan_total: number;
    proxy_in?: number;
    proxy_out?: number;
    proxy_total?: number;
    cn: number;
    ov: number;
    unknown: number;
  }>;
  apps: Array<{
    app: string;
    product: string | null;
    wan_total: number;
    proxy_in?: number;
    proxy_out?: number;
    proxy_total?: number;
    days: number;
  }>;
  since: string;
  until: string;
  error: string | null;
}

export interface ProbeTarget {
  name: string;
  url: string;
  ok: boolean;
  ms: number | null;
  http_status: number | null;
  error: string | null;
}

export interface ProbeResponse {
  targets: ProbeTarget[];
  checked_at: number;
}
