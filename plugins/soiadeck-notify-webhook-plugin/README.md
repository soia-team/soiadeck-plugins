# soiadeck-notify-webhook-plugin

Official SoiaDeck subprocess notification channel plugin delivering sanitized title-and-link alerts to Feishu, WeCom, and Telegram.

## Security invariants

- Pure Python standard library (`runtime: "subprocess"`, `ingress: "local"`).
- Webhook URLs, Feishu signing secrets, and Telegram bot tokens use `x-soiadeck-secret: true` and are read only from `PLUGIN_SECRETS_FILE` (`0600`).
- Only short sanitized titles and navigation jump links are formatted and sent; session bodies, prompts, transcripts, local filesystem paths, and credentials are never read or transmitted.
- Logs contain English diagnostic events only with zero secrets, URLs, tokens, paths, or message bodies.
