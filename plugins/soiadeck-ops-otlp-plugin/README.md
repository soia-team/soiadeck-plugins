# soiadeck-ops-otlp-plugin

Official SoiaDeck plugin exporting platform HTTP request-journal metadata (`t_platform_obs_request` via `GET /api/v1/platform/observability/requests`) to an OpenTelemetry OTLP/HTTP JSON collector using Python standard library only.

- Disabled by default (`enabled: false`).
- Secret authentication header (`auth_header_value`) is stored exclusively in `0600` `secrets.json` and never echoed or logged.
- Only metadata fields are emitted in spans (never request/response bodies, query strings, credentials, or local user paths).
- Collector outages increment `export_failures` reported via `/_internal/health` without impacting platform requests.
