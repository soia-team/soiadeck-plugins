# Local Models (`local-llm`)

Official SoiaDeck external subprocess plugin for the models on this computer. It covers the model catalog, starting and stopping models, chat, inference engines, run history, the model market with downloads, logs, the OpenAI-compatible gateway agents use, and the snapshots the host needs.

## Classification and market metadata

| Field | Current value (`soiadeck-plugin.json`) |
|---|---|
| `plugin_id` | `local-llm` (legacy short-ID allowlist `LEGACY_PLUGIN_ID_ALLOWLIST`) |
| `kind` / `category` | `product` / `tools` |
| `version` (source / latest released) | `0.1.4` / `0.1.3` (`registry.json` ships `0.1.0`–`0.1.3`) |
| `trust_tier` / `runtime` / `memory_limit_mb` | `verified-market` / `subprocess` / `256` |
| `host_api` / `api_version` / `web_protocol` | `>=0.20.0 <1.0.0` / `soiadeck.plugin/v2` / `1` |
| `entrypoints` | `backend`: `backend/main.py`; `web`: `web/dist/index.js` |
| `storage.namespace` / `blob_classes` | `local-llm` / `model-artifact` (`migration_version`: `1`, `config_schema_version`: `1`) |
| `lifecycle` | `state_model`: `soiadeck.plugin-lifecycle/v1`; `initial_state`: `discovered` |
| `locales` | `default_locale`: `zh-CN`; `supported_locales`: `zh-CN` (`locales/zh-CN.json`), `en-US` (`locales/en-US.json`) |
| `display_name_key` | `plugins.local_llm.title` |
| `description_key` | `plugins.local_llm.description` |
| `display_name` | `zh-CN`: 本机模型; `en-US`: Local Models |
| `summary` | `zh-CN`: 查看、下载并运行本机模型，管理推理引擎并通过本地网关提供给各家 Agent。; `en-US`: Browse, download, and run local models, manage inference engines, and serve a local agent gateway. |
| Declarations | 40 local HTTP interfaces (22 `GET` / 18 `POST`), 1 `provides` (`model.catalog:read@1`), 8 `required_platform_capabilities`, 3 `contributions` (`health_card`, `route`, `navigation`) |
| Naming & locale notes | Retains the legacy short ID while coupled to host `DATABASE_BACKED_PLUGIN_IDS`, `context-policy.json`, `config_store.py`, and published releases; package bundles `zh-CN` / `en-US` only, and host 5-locale / wording gaps are tracked in [`docs/c-tier-plugins-and-legacy-naming.md`](../../docs/c-tier-plugins-and-legacy-naming.md). |

### Capabilities and contributions

- **`provides` / `provides_capabilities`**: `model.catalog:read` (contract version `1`)
- **`required_platform_capabilities`** (all contract version `1`):
  - `platform.local-models:context`
  - `platform.model-gateway:control`
  - `platform.host-readings:read`
  - `platform.model-settings:read`
  - `platform.model-settings:request-write`
  - `platform.shell:pick-directory`
  - `platform.shell:open-link`
  - `platform.shell:export-text`
- **`contributions`**:
  - `local-llm.health` (`health_card`, resource `local-llm.health`)
  - `local-llm.route` (`route`, resource `local-llm.home`, `page_id`: `llm`, `space`: `works`, default export `PluginModelsPage`, `sub_routes`: `installed`, `market`, `engines`, `router`, `detail` (`arg_name`: `name`), `chat` (`arg_name`: `config`), `logs` (`arg_name`: `model`), `market-detail` (`arg_name`: `model-id`))
  - `local-llm.navigation` (`navigation`, resource `local-llm.home`, `menu_id`: `local-llm.home`, `label_key`: `platform.rail.local_llm`, `icon`: `host`, `sort_order`: `40`, `page_id`: `llm`, `sub_id`: `installed`)

## Installation and packaging

`local-llm` runs as an external plugin installed from the official SoiaDeck plugin market (`registry.json` + signed GitHub Release assets). No plugin backend code lives in the desktop host repository.

- **End users**: install or upgrade `local-llm` from the SoiaDeck Plugin Market UI. The host downloads the signed release archive, verifies its Ed25519 signature against `keys/official-publishers.json`, and launches `backend/main.py` as an isolated `subprocess`.
- **Contributors / local build**: build the web bundle first (against a SoiaDeck checkout matching `web/host-sdk.lock.json`), then produce an unsigned `.zip` and `*.to-sign.json` payload into the gitignored `dist/` directory:

```bash
python3 tools/build_web.py --plugin plugins/local-llm --host-repo <SOIADECK_REPO>
python3 tools/build_package.py --plugin plugins/local-llm --output-dir dist
```

Release signing happens strictly offline under Owner authorization. Never commit `.zip` archives, `.sig` files, or private keys.

## Separate Python venv for inference engines

The plugin backend itself uses the Python standard library only and requires no third-party pip packages. Inference engines installed via `pip` (`mlx_lm` and `dflash`, Apple Silicon only) live in a **separate Python virtual environment** so engine dependencies stay isolated from both the host and the plugin backend.

- **Default venv path**: `<USER_HOME>/mlx-env`
- **Custom venv path**: set `MLX_VENV` in the environment granted by `platform.local-models:context` (must resolve inside `<USER_HOME>`, otherwise `POST /api/plugins/local-llm/engines/venv` rejects it with `request.invalid_body`).
- **Inspect status**: call `GET /api/plugins/local-llm/engines/base` to inspect `venv.path`, `venv.exists`, `venv.can_create`, `venv.packages`, and base tools (`brew`, `python3`, `git`, `curl`). Note that `venv.exists` is only `true` when `<VENV>/bin/pip --version` succeeds.
- **Create via plugin or manually**:
  - Plugin API: `POST /api/plugins/local-llm/engines/venv` with an `Idempotency-Key` header and optional `{"path": "<USER_HOME>/mlx-env"}`.
  - Manual:

```bash
python3 -m venv <USER_HOME>/mlx-env
```

- **Homebrew-managed engines**: `omlx`, `llama.cpp`, and `ollama` are managed with `brew`. On non-Apple Silicon hosts, MLX-only engines (`mlx_lm`, `dflash`, `omlx`) are hidden.

## Paths and data layout

Never hard-code local machine paths or personal usernames. All runtime directories are supplied by the host through `PLUGIN_*` environment variables and `platform.local-models:context`:

| Placeholder | Meaning |
|---|---|
| `<SOIADECK_HOME>` | SoiaDeck host data root (managed by the host; plugin code never accesses it directly) |
| `<USER_HOME>` | User home from `platform.local-models:context` (`user_home`); the plugin's own `HOME` stays inside its data directory |
| `<MODEL_DIR>` | Configured model directory from `platform.local-models:context` (`models_dirs`, one or more paths); downloads and deletions are strictly confined below `<MODEL_DIR>` without following symlinks |
| `<MODEL_LOGS_DIR>` | Model server logs from `model_logs_dir`; falls back to `<PLUGIN_DATA_DIR>/model-logs` when omitted |
| `<PLUGIN_DATA_DIR>` | Plugin-owned persistent state directory |
| `<PLUGIN_CONFIG_DIR>` | Plugin-owned configuration directory |
| `<PLUGIN_LOGS_DIR>` | Plugin-owned log directory |

Files stored under plugin-owned directories:

- `<PLUGIN_DATA_DIR>/plugin.db`: keeps the version 6 layout of the former built-in plugin (adopted as is; other versions are left untouched and reported as `storage_error`)
- `<PLUGIN_DATA_DIR>/backups/`: holds the last two copies, taken before a plugin version first writes
- `<PLUGIN_DATA_DIR>/owned-processes.json`: lists the processes the plugin started; the host reads it to stop them when the plugin is disabled. A damaged file is kept as `owned-processes.json.damaged-*` and rebuilt from what can still be confirmed when the plugin next becomes active; a file that others could have changed is kept but not believed at all
- `<PLUGIN_DATA_DIR>/router-inference.token`: gateway Bearer token (`0600`); one that others could have read is replaced when the plugin becomes active
- `<PLUGIN_DATA_DIR>/model-runtime.lock`: keeps requests and model changes apart
- `<PLUGIN_DATA_DIR>/writer.lock`: exclusive lifecycle lock ensuring only one active writer process
- `<PLUGIN_DATA_DIR>/operations.db`: keeps tasks, used request keys and chat message IDs for 30 days, never message text
- `<PLUGIN_DATA_DIR>/omlx/`: holds one private directory per `omlx` launch configuration, with its settings, logs and cache
- `<PLUGIN_CONFIG_DIR>/models.json`: holds the launch configurations
- `<PLUGIN_LOGS_DIR>/gateway.log`: the gateway's log

## Runtime and security boundaries

- `runtime`: `subprocess`, Python standard library only; `memory_limit_mb`: `256`
- Every interface is `ingress: local`; the process binds to loopback (`127.0.0.1` or `::1`) and answers only requests carrying `X-SoiaDeck-Proxy-Token` matching `PLUGIN_PROXY_TOKEN`
- The user's home, model directories and ports come from the granted capability `platform.local-models:context`; the plugin's own `HOME` stays inside its data directory
- Child processes get a fresh environment: the user's home, `PATH`, locale and the granted mirror and proxy settings, never a plugin or host credential
- Trust decisions are recorded by the host through `platform.model-gateway:control` before they take effect; the plugin never opens a host database
- Only processes confirmed by the process ledger are ever signalled: same user, own process group, and the recorded start time. A port held by anything else is refused, and a running model the plugin cannot prove it started is listed in `unowned_models` and left alone
- `omlx` gets a settings directory of its own for every launch configuration, because it stores the port and model directory it was started with. The user's own omlx files are neither read nor changed
- Programs are started from argument lists, never through a shell. An edited launch command that needs a shell is refused, and permission to run a model's own code is judged by the final arguments
- A model whose `config.json` names a `model_file` counts as running its own code even without a flag, because some `mlx-lm` releases import that file unasked. This covers the draft model and every model in the directory a shared engine serves. An unreadable `config.json`, or a file the content digest cannot cover, is refused
- Downloads and deletions stay below a configured `<MODEL_DIR>`; every path level is checked and links are not followed
- The gateway is a child process that ends with the plugin. It answers `GET /health` and `POST /v1/chat/completions` only with its own token, never the host's, and asks the host to admit every request; without an answer no model is asked
- The gateway forwards only to launch configurations: an exact name is replaced by the configuration's own model, the process on the port has to be the one serving it, and request fields that load something else (`draft_model`, `adapters` and similar) are refused. Programs that talk to a model's port directly bypass this
- The gateway token lives in one file with mode `0600`, is compared in constant time and appears in no log, record or environment. The host's control credential reaches the gateway over a pipe
- A port held by another program is reported and the next free one is used. A gateway left by an earlier process is ended only when the ledger confirms it and both of its fingerprints match
- Logs are limited to `<MODEL_LOGS_DIR>` and `<PLUGIN_LOGS_DIR>`, and are redacted before they are returned
- Nothing is sampled or probed in the background. Usage is recorded when a page asks for fresh state

## Read-only health checks and status meanings

All read-only probes below never mutate models, databases, or `<MODEL_DIR>`.

| Endpoint | Scope | Key fields / status meanings |
|---|---|---|
| `GET /_internal/health` | Host-internal only (not forwarded by proxy; requires `X-SoiaDeck-Proxy-Token`) | `ok` (`true`), `status` (`"ok"`), `plugin_version`, `lifecycle` (`1`), `lifecycle_role` (`standby` \| `active` \| `released`), `lifecycle_epoch`, `gateway_streams`, `active_work`, `storage_error` (`null` when healthy; see values below) |
| `POST /_internal/local-models/dir-probe` | Host-internal only (read-only; creates no directories) | Request `{"dirs": ["<MODEL_DIR>"]}` (up to 32 paths); returns `probes[]` (`dir`, `exists`, `readable`, `count`, `size_gb`, `models`, `truncated`, `error`) and `duplicates` |
| `GET /_internal/local-models/endpoints` | Host-internal only | Gateway state (`port`, `running`, `healthy`, `compatible`), `gateway_models`, `local_model_ids` (never includes `gateway_token`) |
| `GET /_internal/local-models/configs` | Host-internal only | `services` list of configured model services and port-sharing state |
| `GET /_internal/local-models/summary` | Host-internal only | `available`, `history_rows`, `running_sessions`, `last_test`, `usage` (optional `start_ms` / `end_ms`) |
| `GET /api/plugins/local-llm/gateway` | Proxy interface (`local_source`) | `port`, `wanted_port`, `occupied_by`, `pid`, `running`, `healthy`, `compatible`, `health_error`, `runtime_generation`, `started_at`, `stale`, `log`, `endpoint`, `upstreams` (`error`: `router_stopped` \| `model_probe_failed` \| `null`), `bindings` (`reason`: `router_stopped` \| `model_stopped` \| `model_unrecognized` \| `null`) |
| `GET /api/plugins/local-llm/gateway/token` | Proxy interface (`local_credential`) | Masked metadata only (`masked`, `updated_at`, `path_display` redacted); never returns the raw token |
| `GET http://127.0.0.1:<GATEWAY_PORT>/health` | Local gateway loopback (requires `Host: 127.0.0.1:<GATEWAY_PORT>` and `Authorization: Bearer <GATEWAY_TOKEN>`) | `ok` (`true`), `boundary` (`gateway-token-v1`), `instance`, `data_root_fingerprint`, `scan_ports`, `scan_source` (`"models.json"`), `alive`, `model_count` |

Common `storage_error` values from `/_internal/health`:

- `null`: version 6 database is healthy and writable (when `active`)
- `not_created`: plugin is still in `standby` or has not yet created `<PLUGIN_DATA_DIR>/plugin.db`
- `not_opened`: store has not been initialized yet
- `schema_too_old` / `schema_too_new` / `schema_mismatch` / `not_a_model_database`: existing file does not match the version 6 layout; left untouched on disk (history endpoints return `503 storage.control_unavailable`)
- `backup_failed` / `create_failed` / `unreadable`: pre-write backup, database creation, or read failed; inspect `<PLUGIN_LOGS_DIR>`

Common `lifecycle_role` values:

- `standby`: read-only startup state; writes nothing and never mutates `plugin.db` or `models.json`
- `active`: holds `<PLUGIN_DATA_DIR>/writer.lock`; serves reads, commands, and the gateway
- `released`: handed over during upgrade or shutdown; refuses new writes while draining in-flight streams

## Declared HTTP interfaces (40 total)

All 40 interfaces declare `ingress: "local"`.

### `GET` (22)

- `/api/plugins/local-llm/models` (`local_source`, `query`)
- `/api/plugins/local-llm/models/detail` (`local_credential`, `query`)
- `/api/plugins/local-llm/models/trust-remote-code/audit` (`local_credential`, `query`)
- `/api/plugins/local-llm/services` (`local_credential`, `query`)
- `/api/plugins/local-llm/history/model` (`local_credential`, `query`)
- `/api/plugins/local-llm/history/models` (`local_credential`, `query`)
- `/api/plugins/local-llm/engines` (`local_source`, `query`)
- `/api/plugins/local-llm/engines/base` (`local_source`, `query`)
- `/api/plugins/local-llm/engines/plan` (`local_source`, `query`)
- `/api/plugins/local-llm/market/machine` (`local_credential`, `query`)
- `/api/plugins/local-llm/market/search` (`local_source`, `query`)
- `/api/plugins/local-llm/market/model` (`local_source`, `query`)
- `/api/plugins/local-llm/market/tasks` (`local_source`, `query`)
- `/api/plugins/local-llm/market/tasks-list` (`local_source`, `query`)
- `/api/plugins/local-llm/operations` (`local_credential`, `query`)
- `/api/plugins/local-llm/operations/{operation_id}` (`local_credential`, `query`)
- `/api/plugins/local-llm/chat/caps` (`local_source`, `query`)
- `/api/plugins/local-llm/logs` (`local_credential`, `query`)
- `/api/plugins/local-llm/logs/content` (`local_credential`, `query`)
- `/api/plugins/local-llm/backups` (`local_credential`, `query`)
- `/api/plugins/local-llm/gateway/token` (`local_credential`, `query`)
- `/api/plugins/local-llm/gateway` (`local_source`, `query`)

### `POST` (18)

- `/api/plugins/local-llm/models/start` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/models/stop` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/models/stop-all` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/models/test` (`local_credential`, `command`)
- `/api/plugins/local-llm/models/trust-remote-code` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/engines/install` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/engines/uninstall` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/engines/venv` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/market/install` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/market/uninstall` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/market/cancel` (`local_credential`, `command`)
- `/api/plugins/local-llm/chat` (`local_credential`, `command`)
- `/api/plugins/local-llm/gateway/token/reveal` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/gateway/token/rotate` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/gateway/start` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/gateway/stop` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/gateway/restart` (`local_credential`, `host_action`)
- `/api/plugins/local-llm/gateway/rebind` (`local_credential`, `command`)

## Redacted troubleshooting guide

All log reads via `GET /api/plugins/local-llm/logs` and `GET /api/plugins/local-llm/logs/content` scan only real `.log` files inside `<MODEL_LOGS_DIR>` and `<PLUGIN_LOGS_DIR>` (symlinks are skipped; arbitrary paths are rejected). Before text is returned or written to logs, `backend/redaction.py` automatically replaces:

- `Bearer` / `Basic` authorization values with `<redacted>`
- Common token prefixes (`sk-*`, `hf_*`, `ghp_*`, `gho_*`, `ghs_*`, `xox[abp]-*`) with `<redacted>`
- Embedded URL credentials (`scheme://user:pass@host`) with `scheme://<redacted>@host`
- Key/value secrets (`token`, `secret`, `password`, `passwd`, `api_key`, `credential`, `authorization`, `cookie`) with `<redacted>`
- `<USER_HOME>` and home-directory prefixes with `~`

When sharing diagnostics, keep paths as placeholders (`<SOIADECK_HOME>`, `<USER_HOME>`, `<MODEL_DIR>`) and never paste raw contents of `<PLUGIN_DATA_DIR>/router-inference.token`.

| Symptom | Check (read-only) | Next action |
|---|---|---|
| `models` returns empty or logs `no local models context was granted` | Inspect host capability grant for `platform.local-models:context` and call `POST /_internal/local-models/dir-probe` | Confirm `<MODEL_DIR>` exists, is readable, and is pushed via `/_internal/config` |
| `storage_error` is non-null in `/_internal/health` | Check `storage_error` value and `GET /api/plugins/local-llm/backups` | Leave incompatible `plugin.db` untouched; restore from `<PLUGIN_DATA_DIR>/backups/` or check disk permissions |
| Gateway reports `healthy: false` or `occupied_by` is set | Call `GET /api/plugins/local-llm/gateway` and read `plugin/gateway.log` via `/api/plugins/local-llm/logs/content` | Identify the conflicting listener on `wanted_port`; the gateway picks the next free port automatically unless all candidates are taken |
| Gateway `/health` returns `401` or `403` | Check request `Host` (`127.0.0.1:<GATEWAY_PORT>`), remove browser `Origin`, verify `GET /api/plugins/local-llm/gateway/token` | Ensure the token file has mode `0600` and belongs to the current user; rotate only if compromised |
| `provider.gateway.credentials_unavailable` (`503`) | Call `GET /api/plugins/local-llm/gateway/token` | Verify `<PLUGIN_DATA_DIR>/router-inference.token` is a regular `0600` file owned by the current user; restart plugin to regenerate if invalid |
| `engines/base` reports `venv.exists: false` | Check `venv.path` and `venv.can_create` in `GET /api/plugins/local-llm/engines/base` | Recreate `<USER_HOME>/mlx-env` via `POST /api/plugins/local-llm/engines/venv` or `python3 -m venv <USER_HOME>/mlx-env` |
| Running model appears in `unowned_models` | Check `GET /api/plugins/local-llm/models` | The plugin refuses to signal processes it cannot confirm in `<PLUGIN_DATA_DIR>/owned-processes.json`; stop external processes from where they were launched |

## Known limits

- An `omlx` started by the plugin does not know what the user set in their own omlx: API keys, per-model trust, tuned parameters, the existing cache and a Hugging Face login do not apply. The reverse holds too, so trust granted there cannot bypass the plugin's confirmation
- The default omlx command uses `--headless`, which exists since omlx 0.7.1
- Models served by omlx cannot be confirmed to run their own code. One such model in a directory keeps every omlx model there from starting until it is moved or replaced
- A program that connects to a model's own port bypasses the gateway and its checks

## Lifecycle

A new process starts in `standby` and only reads. The host calls `/_internal/lifecycle` with `take_over`, `resume`, `release` or `host_exit`; the write lock in the data directory allows one active process. If the host disappears, the plugin releases the lock and exits.

Models keep running across a plugin update. The gateway's port moves to the new version while answers that have begun finish in the old one. A model that is still starting and a running download continue under the same operation in the next version; other unfinished tasks are closed as `interrupted`.

## Verify

```bash
python3 -m unittest discover -s plugins/local-llm/tests -p 'test_*.py' -v
python3 -m unittest discover -s tests -p 'test_*.py' -v
python3 tools/verify_repo.py --self-test
python3 tools/verify_repo.py
python3 tools/generate_registry.py --check
python3 tools/build_package.py --self-test
python3 tools/sign_release.py --self-test
git diff --check
```
