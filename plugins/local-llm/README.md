# Local Models (`local-llm`)

Official SoiaDeck subprocess plugin for the models on this computer. It covers the model catalog, starting and stopping models, chat, inference engines, run history, the model market with downloads, logs, the OpenAI-compatible gateway agents use, and the snapshots the host needs.

## Classification and market metadata

| Field | Current value (`soiadeck-plugin.json`) |
|---|---|
| `plugin_id` | `local-llm` (legacy short-ID allowlist `LEGACY_PLUGIN_ID_ALLOWLIST`) |
| `category` | `tools` |
| `version` (source / latest released) | `0.1.3` / `0.1.2` (`registry.json` ships `0.1.0`–`0.1.2`) |
| `trust_tier` / `runtime` / `memory_limit_mb` | `verified-market` / `subprocess` / `256` |
| `host_api` / `api_version` / `web_protocol` | `>=0.20.0 <1.0.0` / `soiadeck.plugin/v2` / `1` |
| `entrypoints` | `backend`: `backend/main.py`; `web`: `web/dist/index.js` |
| `storage.namespace` / `blob_classes` | `local-llm` / `model-artifact` |
| `display_name_key` | `plugins.local_llm.title` |
| `description_key` | `plugins.local_llm.description` |
| `display_name` | `zh-CN`: 本机模型; `en-US`: Local Models |
| `summary` | `zh-CN`: 查看、下载并运行本机模型，管理推理引擎并通过本地网关提供给各家 Agent。; `en-US`: Browse, download, and run local models, manage inference engines, and serve a local agent gateway. |
| Declarations | 40 local HTTP interfaces (22 `GET` / 18 `POST`), 1 `provides` (`model.catalog:read@1`), 8 `required_platform_capabilities`, 3 `contributions` (`health_card`, `route`, `navigation`) |
| Naming & locale notes | Retains the legacy short ID while coupled to host `DATABASE_BACKED_PLUGIN_IDS`, `context-policy.json`, `config_store.py`, and published releases; package bundles `zh-CN` / `en-US` only, and host 5-locale / wording gaps are tracked in [`docs/c-tier-plugins-and-legacy-naming.md`](../../docs/c-tier-plugins-and-legacy-naming.md). |

## Runtime and security boundaries

- `runtime`: `subprocess`, Python standard library only; `memory_limit_mb`: `256`
- Every interface is `ingress: local`; the process binds to loopback and answers only requests carrying `PLUGIN_PROXY_TOKEN`
- The user's home, model directories and ports come from the granted capability `platform.local-models:context`; the plugin's own `HOME` stays inside its data directory
- Child processes get a fresh environment: the user's home, `PATH`, locale and the granted mirror and proxy settings, never a plugin or host credential
- Trust decisions are recorded by the host through `platform.model-gateway:control` before they take effect; the plugin never opens a host database
- Only processes confirmed by the process ledger are ever signalled: same user, own process group, and the recorded start time. A port held by anything else is refused, and a running model the plugin cannot prove it started is listed in `unowned_models` and left alone
- `omlx` gets a settings directory of its own for every launch configuration, because it stores the port and model directory it was started with. The user's own omlx files are neither read nor changed
- Programs are started from argument lists, never through a shell. An edited launch command that needs a shell is refused, and permission to run a model's own code is judged by the final arguments
- A model whose `config.json` names a `model_file` counts as running its own code even without a flag, because some `mlx-lm` releases import that file unasked. This covers the draft model and every model in the directory a shared engine serves. An unreadable `config.json`, or a file the content digest cannot cover, is refused
- Downloads and deletions stay below a configured model directory; every path level is checked and links are not followed
- The gateway is a child process that ends with the plugin. It answers `GET /health` and `POST /v1/chat/completions` only with its own token, never the host's, and asks the host to admit every request; without an answer no model is asked
- The gateway forwards only to launch configurations: an exact name is replaced by the configuration's own model, the process on the port has to be the one serving it, and request fields that load something else (`draft_model`, `adapters` and similar) are refused. Programs that talk to a model's port directly bypass this
- The gateway token lives in one file with mode `0600`, is compared in constant time and appears in no log, record or environment. The host's control credential reaches the gateway over a pipe
- A port held by another program is reported and the next free one is used. A gateway left by an earlier process is ended only when the ledger confirms it and both of its fingerprints match
- Logs are limited to the model log directory and the plugin's own, and are redacted before they are returned
- Nothing is sampled or probed in the background. Usage is recorded when a page asks for fresh state

## Data

- `PLUGIN_DATA_DIR/plugin.db` keeps the version 6 layout of the former built-in plugin. It is adopted as it is; other versions are left untouched and reported as `storage_error`
- `PLUGIN_DATA_DIR/backups/` holds the last two copies, taken before a plugin version first writes
- `PLUGIN_DATA_DIR/owned-processes.json` lists the processes the plugin started; the host reads it to stop them when the plugin is disabled. A damaged file is kept as `owned-processes.json.damaged-*` and rebuilt from what can still be confirmed when the plugin next becomes active; a file that others could have changed is kept but not believed at all
- `PLUGIN_DATA_DIR/router-inference.token` is the gateway token; one that others could have read is replaced when the plugin becomes active
- `PLUGIN_DATA_DIR/model-runtime.lock` keeps requests and model changes apart
- `PLUGIN_LOGS_DIR/gateway.log` is the gateway's log
- `PLUGIN_DATA_DIR/operations.db` keeps tasks, used request keys and chat message ids for 30 days, never message text
- `PLUGIN_CONFIG_DIR/models.json` holds the launch configurations

- `PLUGIN_DATA_DIR/omlx/` holds one private directory per omlx launch configuration, with its settings, logs and cache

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
python3 -m unittest discover -s plugins/local-llm/tests
```
