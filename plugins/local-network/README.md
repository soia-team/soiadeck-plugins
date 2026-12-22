# Local Network Monitor (`local-network`)

Official SoiaDeck subprocess plugin providing read-only local network diagnostics:

- Interface throughput sampling (`route` + `netstat`)
- Outbound connectivity probes (`curl -I`)
- Per-application traffic attribution (`nettop` + `ps` on macOS)
- Optional read-only GeoIP lookup from an already installed `.mmdb` file (pure Python stdlib reader; degrades gracefully when absent)

## Security & Runtime Boundaries

- `runtime`: `subprocess` (Python standard library only, zero third-party dependencies)
- `ingress`: `local` on every declared interface (`remote_access` is never enabled)
- `memory_limit_mb`: `128`
- Subprocesses are always invoked with `shell=False` and an explicit command allowlist
- Reads configuration only from `PLUGIN_CONFIG_DIR/config.json` (triggered via `/_internal/config`); never reads host `SOIADECK_*` secrets
- Persists snapshots strictly under `PLUGIN_DATA_DIR` as JSON files (no custom SQL databases or migration hooks)
- All endpoints require `X-SoiaDeck-Proxy-Token` matching `PLUGIN_PROXY_TOKEN`

## Interfaces

- `GET /_internal/health` / `GET /api/plugins/local-network/health`
- `GET /api/plugins/local-network/network` (`?refresh=1` triggers a new sample)
- `GET /api/plugins/local-network/network/probe`
- `GET /api/plugins/local-network/network/apps` (`?refresh=1` triggers a new per-app sample)
- `GET /api/plugins/local-network/network/apps/history` (`?days=7`)
- `GET /api/plugins/local-network/history/network` (`?hours=24`)
- `POST /_internal/config`
