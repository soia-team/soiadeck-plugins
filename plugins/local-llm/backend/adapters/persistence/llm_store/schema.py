"""The version 6 database layout, retention windows and history metadata."""

from __future__ import annotations

SCHEMA_VERSION = 6
APPLICATION_ID = 0x4C4F4C4D
SCHEMA_CHECKSUM = "sha256:e92bbd898ba434d8507a98e0196a15427f699930be74d3d958cc76a24aa2004f"
SENTINEL_VALUE = f"soiadeck-sql:local-llm:llm:{SCHEMA_VERSION}:{SCHEMA_CHECKSUM}"
LEDGER_NAME = f"llm_v{SCHEMA_VERSION}"

PLUGIN_ID = "local-llm"
MODEL_CATALOG_DOMAIN = "model_catalog"
SAMPLE_RETENTION_DAYS = 14
TEST_RETENTION_DAYS = 180
SESSION_RETENTION_DAYS = 180
MARKET_RETENTION_DAYS = 30
HISTORY_TABLES = (
    "t_llm_models",
    "t_llm_runtime",
    "t_llm_samples",
    "t_llm_sessions",
    "t_llm_tests",
    "t_llm_market_models",
    "t_llm_market_details",
    "t_llm_market_tags",
    "t_llm_market_model_tags",
    "t_llm_market_vendors",
)
HISTORY_TIME_COLUMNS = {
    "t_llm_models": "scanned_at",
    "t_llm_runtime": "updated_at",
    "t_llm_samples": "sampled_at",
    "t_llm_sessions": "started_at",
    "t_llm_tests": "tested_at",
    "t_llm_market_models": "fetched_at",
    "t_llm_market_details": "fetched_at",
    "t_llm_market_vendors": "fetched_at",
}

CREATE_STATEMENTS = (
    'CREATE TABLE t_llm_schema_migrations (version INTEGER PRIMARY KEY, checksum TEXT NOT NULL, sentinel TEXT NOT NULL, applied_at INTEGER NOT NULL, name TEXT, app_version TEXT)',
    'CREATE TABLE t_llm_models (name TEXT PRIMARY KEY, path TEXT NOT NULL, size_bytes INTEGER, size_human TEXT, format TEXT, quant_bits INTEGER, quant_label TEXT, model_type TEXT, layers INTEGER, shards INTEGER, files INTEGER, is_thinking_supported INTEGER, engines_supported_json TEXT, role TEXT, draft_path TEXT, config TEXT, port INTEGER, usage_note TEXT, accel TEXT, config_summary_json TEXT, expected_engine TEXT, scan_version INTEGER, dir_modified_at REAL, scanned_at INTEGER)',
    'CREATE TABLE t_llm_runtime (name TEXT PRIMARY KEY, config TEXT, port INTEGER, engine TEXT, pid INTEGER, state TEXT, role TEXT, is_listening INTEGER, rss_mb REAL, cpu_pct REAL, is_downloading INTEGER, session_id INTEGER, started_at INTEGER, updated_at INTEGER)',
    'CREATE TABLE t_llm_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, model TEXT NOT NULL, config TEXT, port INTEGER, engine TEXT, pid INTEGER, started_at INTEGER NOT NULL, ended_at INTEGER, peak_rss_mb REAL)',
    'CREATE TABLE t_llm_samples (sampled_at INTEGER NOT NULL, model TEXT NOT NULL, pid INTEGER, rss_mb REAL, cpu_pct REAL)',
    'CREATE TABLE t_llm_tests (tested_at INTEGER NOT NULL, model TEXT NOT NULL, config TEXT, port INTEGER, is_ok INTEGER NOT NULL, latency_ms INTEGER, tok_s REAL, completion_tokens INTEGER, error TEXT, ttft_ms INTEGER)',
    'CREATE INDEX ix_llm_sessions__model_started_at ON t_llm_sessions(model, started_at DESC)',
    'CREATE INDEX ix_llm_samples__sampled_at ON t_llm_samples(sampled_at DESC)',
    'CREATE INDEX ix_llm_samples__model_sampled_at ON t_llm_samples(model, sampled_at DESC)',
    'CREATE UNIQUE INDEX uq_llm_samples__sampled_at_model ON t_llm_samples(sampled_at, model)',
    'CREATE INDEX ix_llm_tests__model_tested_at ON t_llm_tests(model, tested_at DESC)',
    'CREATE UNIQUE INDEX uq_llm_tests__tested_at_model ON t_llm_tests(tested_at, model)',
    'CREATE TABLE t_llm_market_vendors (source TEXT NOT NULL, slug TEXT NOT NULL, name_zh TEXT, avatar_url TEXT, github TEXT, org_type INTEGER, kind TEXT, kind_basis TEXT, models_count INTEGER, fetched_at INTEGER, PRIMARY KEY (source, slug))',
    'CREATE TABLE t_llm_market_tags (tag_id INTEGER PRIMARY KEY AUTOINCREMENT, tag TEXT UNIQUE, category TEXT, label_zh TEXT)',
    'CREATE TABLE t_llm_market_model_tags (source TEXT NOT NULL, repo_id TEXT NOT NULL, tag_id INTEGER NOT NULL, PRIMARY KEY (source, repo_id, tag_id))',
    'CREATE TABLE t_llm_market_models (source TEXT NOT NULL, repo_id TEXT NOT NULL, author TEXT, name TEXT, format TEXT, quant_bits INTEGER, size_bytes INTEGER, size_basis TEXT, params_total INTEGER, params_active INTEGER, is_moe INTEGER, pipeline_tag TEXT, is_gated INTEGER, downloads INTEGER, likes INTEGER, last_modified_at TEXT, arch_json TEXT, fit_label TEXT, fit_pct REAL, max_ctx INTEGER, machine_key TEXT, fetched_at INTEGER, PRIMARY KEY (source, repo_id))',
    'CREATE TABLE t_llm_market_details (source TEXT NOT NULL, repo_id TEXT NOT NULL, license TEXT, readme TEXT, files_json TEXT, weight_bytes INTEGER, total_bytes INTEGER, page_url TEXT, fetched_at INTEGER, PRIMARY KEY (source, repo_id))',
    'CREATE INDEX ix_llm_market_vendors__kind ON t_llm_market_vendors(kind)',
    'CREATE INDEX ix_llm_market_models__downloads ON t_llm_market_models(downloads DESC)',
    'CREATE INDEX ix_llm_market_models__size_bytes ON t_llm_market_models(size_bytes)',
    'CREATE INDEX ix_llm_market_models__pipeline_tag ON t_llm_market_models(pipeline_tag)',
    'CREATE INDEX ix_llm_market_models__fit_label ON t_llm_market_models(fit_label)',
    'CREATE INDEX ix_llm_market_models__source_fetched_at ON t_llm_market_models(source, fetched_at DESC)',
    'CREATE INDEX ix_llm_market_model_tags__tag_id ON t_llm_market_model_tags(tag_id)',
    'CREATE TABLE t_llm_plugin_config (id INTEGER PRIMARY KEY CHECK(id = 1), payload_json TEXT NOT NULL)',
    "INSERT INTO t_llm_plugin_config(id, payload_json) VALUES (1, '{}')",
    'CREATE TABLE t_plugin_revisions (plugin_id TEXT NOT NULL, domain_id TEXT NOT NULL, version INTEGER NOT NULL CHECK(version >= 0), db_instance_id TEXT NOT NULL, restore_generation INTEGER NOT NULL CHECK(restore_generation >= 0), PRIMARY KEY (plugin_id, domain_id))',
)


class LlmStoreError(RuntimeError):
    """The database cannot be used; ``code`` says why."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)
