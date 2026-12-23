# Local Models (`local-llm`)

Official SoiaDeck subprocess plugin for the models on this computer. This version covers reading: the model catalog, inference engines, run history, the model market and the snapshots the host needs. Starting models, downloads, chat and the gateway follow.

## Runtime and security boundaries

- `runtime`: `subprocess`, Python standard library only; `memory_limit_mb`: `256`
- Every interface is `ingress: local`; the process binds to loopback and answers only requests carrying `PLUGIN_PROXY_TOKEN`
- The user's home, model directories and ports come from the granted capability `platform.local-models:context`; the plugin's own `HOME` stays inside its data directory
- Child processes get a fresh environment: the user's home, `PATH`, locale and the granted mirror and proxy settings, never a plugin or host credential
- Trust decisions are read from the host through `platform.model-gateway:control`; the plugin never opens a host database
- Nothing is sampled or probed in the background. Usage is recorded when a page asks for fresh state

## Data

- `PLUGIN_DATA_DIR/plugin.db` keeps the version 6 layout of the former built-in plugin. It is adopted as it is; other versions are left untouched and reported as `storage_error`
- `PLUGIN_DATA_DIR/backups/` holds the last two copies, taken before a plugin version first writes
- `PLUGIN_CONFIG_DIR/models.json` holds the launch configurations

## Lifecycle

A new process starts in `standby` and only reads. The host calls `/_internal/lifecycle` with `take_over`, `resume`, `release` or `host_exit`; the write lock in the data directory allows one active process. If the host disappears, the plugin releases the lock and exits.

## Verify

```bash
python3 -m unittest discover -s plugins/local-llm/tests
```
