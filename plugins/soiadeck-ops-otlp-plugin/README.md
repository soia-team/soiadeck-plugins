# `soiadeck-ops-otlp-plugin`

Official SoiaDeck subprocess plugin exporting platform HTTP request-journal metadata (`t_platform_obs_request` via `GET /api/v1/platform/observability/requests`) to an OpenTelemetry OTLP/HTTP JSON collector using the Python standard library only.

## Classification & Market Metadata

| Field | Current Value (`soiadeck-plugin.json`) |
|---|---|
| `plugin_id` | `soiadeck-ops-otlp-plugin` |
| `version` | `0.1.1` |
| `kind` | `product` |
| `category` | `tools` |
| `trust_tier` | `verified-market` |
| `runtime` / `memory_limit_mb` | `subprocess` / `128` |
| `api_version` / `host_api` | `soiadeck.plugin/v2` / `>=0.18.0 <1.0.0` |
| `entrypoints` | `backend`: `backend/main.py`; `web`: `""` |
| `storage.namespace` / `blob_classes` | `soiadeck-ops-otlp-plugin` / `[]` |
| `display_name_key` | `plugins.otlp_exporter.title` |
| `description_key` | `plugins.otlp_exporter.description` |
| `display_name` | `zh-CN`: OpenTelemetry 追踪导出器; `en-US`: OpenTelemetry Trace Exporter |
| `summary` | `zh-CN`: 将平台只读请求流水元数据以 OTLP/HTTP JSON 格式导出至 OpenTelemetry 收集器。; `en-US`: Exports read-only request journal metadata in OTLP/HTTP JSON format to an OpenTelemetry collector. |
| `provides` | `soiadeck-ops-otlp-plugin.telemetry:read`, `soiadeck-ops-otlp-plugin.telemetry:execute` (all contract v1) |
| `required_platform_capabilities` | `platform.observability:read` (contract v1) |
| `contributions` | `soiadeck-ops-otlp-plugin.settings` (`settings`), `soiadeck-ops-otlp-plugin.health` (`health_card`) |
| Release status | `0.1.0` released in `registry.json`; `0.1.1` source update pending release signing |

## Interfaces

Declared local-only HTTP interfaces (`ingress: "local"`):

- `GET /api/plugins/soiadeck-ops-otlp-plugin/health` (requires `soiadeck-ops-otlp-plugin.telemetry:read`)
- `GET /api/plugins/soiadeck-ops-otlp-plugin/status` (requires `soiadeck-ops-otlp-plugin.telemetry:read`)
- `POST /api/plugins/soiadeck-ops-otlp-plugin/flush` (requires `soiadeck-ops-otlp-plugin.telemetry:execute`, `idempotency: "natural"`)

Internal subprocess control endpoints (guarded by `X-SoiaDeck-Proxy-Token` matching `PLUGIN_PROXY_TOKEN`):

- `GET /_internal/health` (alias `/health`)
- `POST /_internal/config`

## Settings & Prerequisites

Requires a reachable OTLP/HTTP JSON traces endpoint when enabled. Export is disabled by default (`enabled: false`):

- `enabled` (`boolean`, default `false`)
- `collector_endpoint` (`string`, default `""`, e.g., `http://127.0.0.1:4318/v1/traces`)
- `auth_header_name` (`string`, default `"Authorization"`)
- `auth_header_value` (`string`, `x-soiadeck-secret: true`, stored in `0600` `secrets.json`)
- `poll_interval_seconds` (`integer`, 1..300, default `2`)
- `service_name` (`string`, default `"soiadeck"`)

## Security & Runtime Boundaries

- Pure Python standard library (`runtime: "subprocess"`, `ingress: "local"`, `memory_limit_mb: 128`).
- Public settings live in `PLUGIN_CONFIG_DIR/settings.json`; `auth_header_value` is stored exclusively in `0600` `PLUGIN_SECRETS_FILE` (`secrets.json`) and is never echoed or logged.
- Only metadata fields are emitted in spans (never request/response bodies, query strings, credentials, or local user paths).
- Collector outages increment `export_failures` reported via `/_internal/health` without impacting platform requests.
- Package bundles five locale files (`zh-CN`, `zh-TW`, `en-US`, `ja-JP`, `de-DE`).

## Usage & Lifecycle

1. **Install**: Stage the verified package archive (`soiadeck-ops-otlp-plugin-<version>.zip`) into the isolated plugin directory; no third-party dependencies are required.
2. **Configure**: Keep `enabled: false` until `collector_endpoint` is set in `PLUGIN_CONFIG_DIR/settings.json` (and optional `auth_header_value` in `0600` `PLUGIN_SECRETS_FILE`).
3. **Start & Probe**: SoiaDeck launches `backend/main.py` on loopback with `PLUGIN_PROXY_TOKEN`. Verify readiness via `GET /api/plugins/soiadeck-ops-otlp-plugin/health` or `GET /_internal/health`, inspect counters via `GET /api/plugins/soiadeck-ops-otlp-plugin/status`, reload updated config via `POST /_internal/config`, and trigger an immediate cycle via `POST /api/plugins/soiadeck-ops-otlp-plugin/flush`.
4. **Stop & Uninstall**: Sending `SIGTERM` stops the worker thread and closes the loopback listener cleanly. Removing the plugin directory and its isolated `PLUGIN_CONFIG_DIR` / `PLUGIN_DATA_DIR` / runtime files leaves zero residue.

## Local Verification

```bash
python3 -m unittest discover -s plugins/soiadeck-ops-otlp-plugin/tests -p "test_*.py" -v
python3 tools/build_package.py --plugin plugins/soiadeck-ops-otlp-plugin --output-dir dist
```
