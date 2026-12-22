---
trigger: model_decision
description: Load when changing keys, plugin manifests, backend security boundaries, assets or signing scripts
---
<!-- 生成物：真源在规则仓 projects/soiadeck-plugins/agent-10-security-signing.md，改真源勿手改。source-sha256: dcf1f809ed7aad11834080fcfa6fe44480bda6ddc16b79afd0332fb55fde664b -->

# SoiaDeck Plugins security and signing boundaries

## Offline private-key boundary

1. **Private keys stay strictly offline**: Never generate, read, print, log, commit or embed Ed25519 private keys in source code, test fixtures, CI workflows or reports.
2. **Public keys only in Git**: `keys/official-publishers.json` stores only public keys, key IDs, lifecycle status and 26-character fingerprints.
3. **Unsigned artifacts from contributors**: Executors and external partners produce source changes, unsigned `.zip` packages and unsigned `*.to-sign.json` payloads only. Official signatures (`*.sig`, `registry.json.sig`, `revocations.json.sig`) are produced only by the controller under Owner authorization using the offline signing key.

## Plugin runtime security boundaries

4. **Local ingress by default**: Official plugins must keep `ingress: "local"` (or omit `ingress`) and must never set `remote_access: true` unless explicitly authorized by an accepted security ADR and Owner sign-off.
5. **Subprocess and secret isolation**: Invoke subprocesses only with `shell=False` (or avoid subprocess execution altogether). Never read, log or forward host `SOIADECK_*` environment secrets or credentials; read only explicitly declared settings delivered via `/_internal/config`.
6. **Resource and persistence caps**: Declare `memory_limit_mb <= 512`. Declare no custom SQL migration hooks (`ADR-0021`) and never touch `~/.soiadeck` directly from plugin code or tests.
7. **Static asset XSS ban**: SVG and static assets under `plugins/*/assets/` must never contain `<script>`, `javascript:` URIs, external executable loads or inline `on*=` event handlers.
8. **Mandatory security review**: Security-sensitive plugins (including `browser-host`, `local-network`, `local-llm`, `soia-cleaner`, or any plugin accessing network, filesystem, OS permissions or host processes) require controller line-by-line review plus an independent security review before merging to `main`.
