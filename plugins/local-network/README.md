# Local Network Monitor (`local-network`)

Official SoiaDeck subprocess plugin providing read-only local network diagnostics:

- Interface throughput sampling (`route` + `netstat`)
- Outbound connectivity probes (`curl -I`)
- Per-application traffic attribution (`nettop` + `ps` on macOS)
- Optional read-only GeoIP lookup from an already installed `.mmdb` file (pure Python stdlib reader; degrades gracefully when absent)

## Classification & Market Metadata

| Field | Current Value (`soiadeck-plugin.json`) |
|---|---|
| `plugin_id` | `local-network` (legacy short-ID allowlist `LEGACY_PLUGIN_ID_ALLOWLIST`) |
| `category` | `tools` |
| `version` (source / latest released) | `0.2.1` / `0.2.0` |
| `trust_tier` / `runtime` / `memory_limit_mb` | `verified-market` / `subprocess` / `128` |
| `host_api` / `api_version` / `web_protocol` | `>=0.20.0 <1.0.0` / `soiadeck.plugin/v2` / `1` |
| `entrypoints` | `backend`: `backend/main.py`; `web`: `web/dist/index.js` |
| `storage.namespace` / `blob_classes` | `local-network` / `network-snapshot` |
| `display_name_key` | `plugins.local_network.title` |
| `description_key` | `plugins.local_network.description` |
| `display_name` | `zh-CN`: 本地网络监控; `en-US`: Local Network Monitor |
| `summary` | `zh-CN`: 提供只读的网卡收发速率采样、外网连通性探测与按应用流量统计。; `en-US`: Provides read-only interface throughput sampling, connectivity probes, and per-app traffic stats. |
| Declarations | 6 local HTTP interfaces (6 `GET`), 1 `provides` (`network.health:read@1`), 0 `required_platform_capabilities`, 4 `contributions` (`health_card`, `settings`, `route`, `navigation`) |
| Naming & locale notes | Retains the legacy short ID while coupled to host `DATABASE_BACKED_PLUGIN_IDS`, `context-policy.json`, `config_store.py`, and published releases; package bundles `zh-CN` / `en-US` only, and host 5-locale / wording gaps are tracked in [`docs/c-tier-plugins-and-legacy-naming.md`](../../docs/c-tier-plugins-and-legacy-naming.md). |

## Security & Runtime Boundaries

- `runtime`: `subprocess` (Python standard library only, zero third-party dependencies)
- `ingress`: `local` on every declared interface (`remote_access` is never enabled)
- `memory_limit_mb`: `128`
- Subprocesses are always invoked with `shell=False` and an explicit command allowlist
- Reads configuration only from `PLUGIN_CONFIG_DIR/config.json` (triggered via `/_internal/config`); never reads host `SOIADECK_*` secrets
- Samples throughput every 5 seconds and per-app traffic every 15 seconds while the plugin runs; connectivity probes run only on request
- Persists only under `PLUGIN_DATA_DIR` as files (no custom SQL databases or migration hooks): per-minute throughput rollups in daily append-only files, probe results and daily app flows as atomically replaced JSON, all kept for 14 days
- All endpoints require `X-SoiaDeck-Proxy-Token` matching `PLUGIN_PROXY_TOKEN`

## Interfaces

- `GET /_internal/health` / `GET /api/plugins/local-network/health`
- `GET /api/plugins/local-network/network` (`?refresh=1` triggers a new sample)
- `GET /api/plugins/local-network/network/probe`
- `GET /api/plugins/local-network/network/apps` (`?refresh=1` triggers a new per-app sample)
- `GET /api/plugins/local-network/network/apps/history` (`?days=7`)
- `GET /api/plugins/local-network/history/network` (`?hours=24`, up to 168)
- `POST /_internal/config`
