import type { FitLabel } from "../../i18n/fit-labels";
import type { ModelService } from "../../lib/shared-service";

export type ModelState = "checking" | "downloading" | "loading" | "referenced" | "running" | "stopped" | "unknown";

export interface ActiveModelOperation {
  operation_id: string;
  kind: "model_start" | "model_stop";
  state: "queued" | "running";
  created_at?: number | null;
  started_at?: number | null;
}

export interface ModelRuntime {
  pid: number | null;
  port: number | null;
  engine: string | null;
  role: "main" | "draft" | null;
  rss_mb: number | null;
  rss_bytes?: number | null;
  cpu_pct: number | null;
  listening?: boolean;
  updated_at?: number;
}

export interface ModelLastTest {
  ts: number;
  ok: boolean;
  latency_ms?: number | null;
  ttft_ms?: number | null;
  tok_s?: number | null;
  completion_tokens?: number | null;
  error?: string | null;
}

export interface ModelDownloadProgress {
  task_id?: string | null;
  state?: string | null;
  bytes_done?: number | null;
  bytes_total?: number | null;
  files_done?: number | null;
  files_total?: number | null;
  speed_bps?: number | null;
  eta_seconds?: number | null;
}

export interface ModelTrustAuditRecord {
  seq?: number | null;
  recorded_at?: string | number | null;
  principal_profile_id?: string | null;
  route_id?: string | null;
  outcome?: string | null;
  action?: string | null;
  model_name?: string | null;
  model_digest?: string | null;
}

export interface ModelTrustAuditSummary {
  available: boolean;
  count: number;
  last_event: ModelTrustAuditRecord | null;
}

export interface Model {
  name: string;
  config: string | null;
  path: string;
  path_display: string;
  size: string;
  size_bytes: number;
  files?: number | null;
  resident_bytes?: number | null;
  last_test?: ModelLastTest | null;
  download_progress?: ModelDownloadProgress | null;
  format: string;
  format_traits: string;
  engine: string | null;
  engine_current: string | null;
  engine_expected: boolean;
  engines_supported: string[];
  accel: string | null;
  quant_bits: number | null;
  model_type: string | null;
  usage: string | null;
  machine_fit: MarketFit | null;
  asset_role: string | null;
  recommended: boolean;
  running: ModelRuntime | null;
  downloading: boolean;
  supports_thinking: boolean;
  runnable?: boolean;
  unsupported_reason?: string | null;
  unsupported_reason_code?: string | null;
  unsupported_reason_args?: Record<string, string | number> | null;
  suggested_engines?: string[];
  shards: number | null;
  port: number | null;
  state: ModelState;
  state_age_seconds: number | null;
  state_updated_at: number | null;
  config_registered: string | null;
  runtime: ModelRuntime | null;
  runtime_generation?: string | null;
  active_operation?: ActiveModelOperation | null;
  service?: ModelService | null;
  custom_code_detected?: boolean;
  trust_remote_code?: boolean;
  trust_remote_code_supported?: boolean;
  trust_remote_code_unsupported_reason?: string | null;
  trust_remote_code_audit?: ModelTrustAuditSummary | null;
  layers?: number | null;
  kv_heads?: number | null;
  ctx_max?: number | null;
  arch?: MarketArch | null;
  fit_curve?: MarketFitPoint[] | null;
  max_ctx?: number | null;
  max_ctx_human?: string | null;
  max_ctx_note?: string | null;
  max_ctx_limit?: "model" | "machine" | null;
  basis?: MarketFitBasis | null;
  fit_basis_note?: string | null;
  gpu_limit_bytes?: number | null;
  gpu_limit_human?: string | null;
}

export interface ModelsResponse {
  models: Model[];
  count: number;
  error: string | null;
  source: string;
  fleet_runtime_generation?: string | null;
  db_available: boolean;
  assets_rescanned: boolean;
  assets_scanned_at: number | null;
  state_updated_at: number | null;
  state_age_seconds: number | null;
  state_interval: number;
  now: number;
  last_test?: (ModelLastTest & { model?: string; config?: string | null; port?: number | null }) | null;
}

export interface MarketMachine {
  /** darwin / linux / win32 */
  platform?: string;
  is_apple_silicon?: boolean;
  homebrew_prefix?: string | null;
  memory_kind?: "unified" | "estimated";
  available_bytes?: number | null;
  available_human?: string | null;
  vram_bytes?: number | null;
  vram_human?: string | null;
  low_memory?: boolean;
  fit_supported?: boolean;
  fit_unsupported_note?: string | null;
  chip: string | null;
  gpu_limit_bytes?: number | null;
  gpu_limit_human?: string | null;

  mem_bytes: number | null;
  mem_human: string | null;
  gpu_cores: number | null;
  disk_free_bytes: number | null;
  disk_free_human: string | null;
  engines: Array<{
    name: string;
    installed: boolean;
    path: string | null;
    how: string;
  }>;
  tiers: Array<{
    label: string;
    max_bytes: number | null;
    max_human: string | null;
  }>;
  models_dirs: Array<{
    path: string;
    free_bytes: number | null;
    writable: boolean;
  }>;
  downloader?: "aria2c" | "urllib" | null;
}

export type MarketSourceId = "hf" | "ms";

export type MarketSort = "downloads" | "likes" | "modified" | "trending";

export interface MarketSource {
  id: MarketSourceId;
  name: string;
  ok: boolean;
  ms: number | null;
  error: string | null;
  total?: number | null;
  note?: string | null;
}

export type MarketFitLabel = FitLabel;

export interface MarketFitPoint {
  ctx: number;
  label?: string | null;
  need_bytes: number | null;
  need_human?: string | null;
  pct: number | null;
  fit: MarketFitLabel;
  default?: boolean;
  model_max?: boolean;
}

export interface MarketArch {
  layers: number;
  kv_heads: number;
  k_len: number;
  v_len: number;
  hidden: number;
  ctx_max: number;
  name?: string | null;
  heads?: number | null;
}

export type MarketFitBasis = "gguf-header" | "mlx-config" | "size-only";

export interface MarketFitCurve {
  fit_curve?: MarketFitPoint[] | null;
  max_ctx?: number | null;
  max_ctx_human?: string | null;
  max_ctx_note?: string | null;
  max_ctx_limit?: "model" | "machine" | null;
  basis?: MarketFitBasis | null;
  fit_basis_note?: string | null;
  arch?: MarketArch | null;
  gpu_limit_bytes?: number | null;
  gpu_limit_human?: string | null;
}

export interface MarketFit extends MarketFitCurve {
  label: MarketFitLabel;
  pct: number | null;
  note: string | null;
  ctx?: number | null;
  need_bytes?: number | null;
  need_human?: string | null;
}

export interface MarketModel {
  id: string;
  author: string;
  name: string;
  downloads: number | null;
  likes: number | null;
  last_modified: string | null;
  format: string | null;
  quant_bits: number | null;
  size_bytes: number | null;
  size_human: string | null;
  size_basis: "safetensors" | "blobs" | "estimated" | "unknown";
  gated: boolean | null;
  private?: boolean | null;
  license?: string | null;
  moe: boolean | null;
  engines: string[];
  task?: string | null;
  sources: MarketSourceId[];
  installed: boolean;
  machine_fit: MarketFit | null;
}

export interface MarketSearchResponse {
  query: string;
  sources: MarketSource[];
  models: MarketModel[];
  page?: number;
  limit?: number;
  has_more?: boolean;
  filtered_out?: number;
}

export interface MarketTask {
  task_id: string;
  id: string;
  source: MarketSourceId;
  dir: string;
  target: string;
  state: "downloading" | "verifying" | "done" | "failed" | "cancelled";
  downloader: "aria2c" | "urllib";
  files_total: number;
  files_done: number;
  bytes_total: number | null;
  bytes_done: number;
  speed_bps: number | null;
  eta_seconds: number | null;
  error: string | null;
  started_at: number;
  finished_at: number | null;
}

export interface MarketTasksResponse {
  tasks: MarketTask[];
}

export interface MarketTaskOption {
  slug: string;
  label?: string;
  hot?: boolean;
}

export interface MarketTaskOptionsResponse {
  tasks: MarketTaskOption[];
}

export interface MarketLocal {
  name: string;
  path: string | null;
  size_bytes: number | null;
  size_human: string | null;
  files: number;
  running: boolean | null;
  state?: "stopped" | "running" | "loading" | "checking" | "referenced" | "downloading" | "unknown";
  blocked_reason?: string | null;
  installed_at: number | null;
}

export interface MarketQuantized {
  id: string;
  format: "MLX" | "GGUF";
  quant_bits: number | null;
  downloads: number | null;
  size_bytes: number | null;
  size_human: string | null;
  installed: boolean;
  machine_fit: MarketFit | null;
}

export interface MarketModelFile {
  name: string;
  size: number | null;
  human: string | null;
}

export interface MarketModelDetail extends MarketFitCurve {
  id: string;
  source: MarketSourceId;
  gated: boolean | null;
  private?: boolean | null;
  quantized: MarketQuantized[] | null;
  local: MarketLocal | null;
  license: string | null;
  tags: string[];
  files: MarketModelFile[];
  weight_bytes: number | null;
  total_bytes: number | null;
  size_basis: "safetensors" | "blobs" | "estimated" | "unknown";
  machine_fit: MarketFit | null;
  readme: string | null;
  last_modified: string | null;
  page_url?: string | null;
  error?: string | null;
}

export interface EngineRow {
  name: string;
  exe: string;
  installed: boolean;
  path: string | null;
  how: string | null;
  version: string | null;
  manager: "pip" | "brew" | null;
  package: string | null;
  formats: string[];
  desc: string | null;
  upgrade_command: string | null;
}

export interface AccelRow {
  name: string;
  engine: string;
  ready: boolean;
  needs: string;
  note: string;
}

export interface EnginesResponse {
  is_apple_silicon?: boolean;
  pip_needed?: boolean;
  venv: { path: string; exists: boolean; source: string; visible?: boolean };
  engines: EngineRow[];
  accels: AccelRow[];
}

export interface EnginePlan {
  name: string;
  action: "install" | "uninstall";
  command: string;
  manager: "pip" | "brew" | null;
  package: string | null;
  installed: boolean;
  version: string | null;
  venv: string;
  venv_ok: boolean;
  formats: string[];
  desc: string | null;
  blockers: string[];
  notes: string[];
  home?: string | null;
  alt?: string | null;
  needs_brew?: boolean;
  can_proceed: boolean;
  error?: string;
}

export interface EngineOpResult {
  name: string;
  action: string;
  command: string;
  returncode: number;
  ok: boolean;
  installed: boolean;
  version: string | null;
  output: string;
  error?: string;
}

export interface BaseTool {
  name: string;
  installed: boolean;
  path: string | null;
  version: string | null;
  why: string;
  home: string | null;
}

export interface InstallMethod {
  id: "pip" | "brew";
  name: string;
  ready: boolean;
  covers: string[];
  note: string;
  impact: string;
}

export interface BaseEnvResponse {
  platform: string;
  is_apple_silicon?: boolean;
  brew_prefix?: string | null;
  tools: BaseTool[];
  methods: InstallMethod[];
  ready_methods: string[];
  blocked_engines: Array<{ engine: string; needs: string | null; home: string | null; alt: string | null }>;
  summary: string;
  venv: {
    path: string;
    exists: boolean;
    can_create: boolean;
    packages?: Array<{ name: string; version: string }>;
  };
}

export interface VenvCreateResult {
  path?: string;
  created?: boolean;
  returncode?: number;
  error?: string | null;
  note?: string | null;
  output?: string;
}

export interface DirProbe {
  dir: string;
  exists: boolean;
  readable: boolean;
  count: number;
  models: Array<{ name: string; kind: string; size_gb: number }>;
  truncated?: boolean;
  error: string | null;
}

export interface DirDup {
  name: string;
  kept: string;
  skipped: string;
}

export interface ModelsDirInfo {
  dirs: string[];
  source: string;
  default: string;
  env_name: string;
  env_sep: string;
  shadowed_by_env: boolean;
  active_dirs: string[];
  probes?: DirProbe[];
  probe?: DirProbe;
  duplicates?: DirDup[];
  restart_required?: boolean;
  note?: string;
  warning?: string;
  version: number | null;
  degraded?: boolean;
}

export interface ModelsDirSaveAck {
  ok: true;
  version: number;
  replayed: boolean;
}
