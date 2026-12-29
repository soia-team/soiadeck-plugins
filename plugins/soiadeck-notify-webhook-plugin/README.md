# `soiadeck-notify-webhook-plugin`

Official SoiaDeck subprocess notification channel plugin delivering sanitized title-and-link alerts to Feishu, WeCom, and Telegram.

## Classification & Market Metadata

| Field | Current Value (`soiadeck-plugin.json`) |
|---|---|
| `plugin_id` | `soiadeck-notify-webhook-plugin` |
| `version` | `0.1.1` |
| `kind` | `product` |
| `category` | `notify` |
| `trust_tier` | `verified-market` |
| `runtime` / `memory_limit_mb` | `subprocess` / `128` |
| `api_version` / `host_api` | `soiadeck.plugin/v2` / `>=0.18.0 <1.0.0` |
| `entrypoints` | `backend`: `backend/main.py`; `web`: `""` |
| `storage.namespace` / `blob_classes` | `soiadeck-notify-webhook-plugin` / `[]` |
| `display_name_key` | `plugins.webhook_notify.title` |
| `description_key` | `plugins.webhook_notify.description` |
| `display_name` | `zh-CN`: 通知外发渠道（Webhook）; `en-US`: Webhook Notification Channels |
| `summary` | `zh-CN`: 通过飞书、企业微信与 Telegram 推送脱敏通知提醒，仅含标题与跳转链接。; `en-US`: Sends sanitized title-and-link alerts to Feishu, WeCom, and Telegram without session bodies. |
| `provides` | `soiadeck-notify-webhook-plugin.notifications:subscribe`, `soiadeck-notify-webhook-plugin.delivery:send`, `soiadeck-notify-webhook-plugin.status:read` (all contract v1) |
| `required_platform_capabilities` | `[]` |
| `contributions` | `soiadeck-notify-webhook-plugin.settings` (`settings`), `soiadeck-notify-webhook-plugin.health` (`health_card`) |
| Release status | `0.1.0` released in `registry.json`; `0.1.1` source update pending release signing |

## Interfaces

Declared local-only HTTP interfaces (`ingress: "local"`):

- `GET /api/plugins/soiadeck-notify-webhook-plugin/health` (requires `soiadeck-notify-webhook-plugin.status:read`)
- `GET /api/plugins/soiadeck-notify-webhook-plugin/status` (requires `soiadeck-notify-webhook-plugin.status:read`)

Internal subprocess control endpoints (guarded by `X-SoiaDeck-Proxy-Token` matching `PLUGIN_PROXY_TOKEN`):

- `GET /_internal/health` (alias `/health`)
- `POST /_internal/config`
- `POST /_internal/notifications`

## Settings & Prerequisites

All webhook channels are disabled by default (`feishu_enabled`, `wecom_enabled`, `telegram_enabled` default to `false`). Public settings live in `PLUGIN_CONFIG_DIR/settings.json`:

- Event switches: `notify_needs_me` (`true`), `notify_turn_completed` (`true`), `notify_turn_failed` (`true`)
- Link formatting: `app_base_url` (`""`, defaults to relative route link)
- Feishu: `feishu_enabled` (`false`), secret `feishu_webhook_url`, optional secret `feishu_signing_secret`
- WeCom: `wecom_enabled` (`false`), secret `wecom_webhook_url`
- Telegram: `telegram_enabled` (`false`), secret `telegram_bot_token`, `telegram_chat_id` (`""`), `telegram_api_base_url` (`"https://api.telegram.org"`)

## Security Invariants

- Pure Python standard library (`runtime: "subprocess"`, `ingress: "local"`, `memory_limit_mb: 128`).
- Webhook URLs, Feishu signing secrets, and Telegram bot tokens use `x-soiadeck-secret: true` and are read only from `PLUGIN_SECRETS_FILE` (`0600`).
- Only short sanitized titles and navigation jump links are formatted and sent; session bodies, prompts, transcripts, local filesystem paths, and credentials are never read or transmitted.
- Logs contain English diagnostic events only with zero secrets, URLs, tokens, paths, or message bodies.
- Package bundles five locale files (`zh-CN`, `zh-TW`, `en-US`, `ja-JP`, `de-DE`).

## Local Verification

```bash
python3 -m unittest discover -s plugins/soiadeck-notify-webhook-plugin/tests -p "test_*.py" -v
python3 tools/build_package.py --plugin plugins/soiadeck-notify-webhook-plugin --output-dir dist
```
