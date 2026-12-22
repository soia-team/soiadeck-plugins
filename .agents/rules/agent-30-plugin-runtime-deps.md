---
trigger: model_decision
description: Load when authoring or migrating plugins under plugins/ or updating schemas/
---
<!-- 生成物：真源在规则仓 projects/soiadeck-plugins/agent-30-plugin-runtime-deps.md，改真源勿手改。source-sha256: 021b988467942e00fbabb87468f6165be3961d899756e1c2976120da40530ae1 -->

# SoiaDeck Plugins runtime, dependencies and migration rules

## Dependency and packaging boundaries

1. **Pure Python standard library in plugins**: All code under `plugins/*/backend/` must use Python standard library modules only. Third-party packages (`PyNaCl`, `requests`, `jsonschema`, `sqlalchemy`, etc.) are strictly forbidden under `plugins/`.
2. **Tooling dependencies stay isolated**: `PyNaCl` and `jsonschema` are permitted only in `tools/` verification, packaging and signing scripts pinned in `tools/requirements-dev.txt`.
3. **No binary packages in Git**: Built `.zip` archives and `.sig` signature files are published exclusively as GitHub Release assets (`releases/download/...`), never committed to Git history.
4. **Manifest v2 single contract**: Every plugin lives at `plugins/<plugin_id>/` with `soiadeck-plugin.json` whose `plugin_id` matches the directory name and validates cleanly against `schemas/plugin-manifest-v2.schema.json`. Keep localized display metadata in the plugin's declared locale files without hardcoded unlocalized strings.

## Schema mirror and built-in migration discipline

5. **Byte-for-byte schema mirror**: `schemas/plugin-manifest-v2.schema.json` and `schemas/capability-descriptor.schema.json` must remain byte-for-byte identical to the canonical schemas in the SoiaDeck main repository (`platform/backend/soiadeck_platform/plugin_runtime/contracts/schemas/`). Never drift locally; sync from the main repository first.
6. **Migrating built-in plugins out of the main repo**: When migrating former built-in plugins into `soia-team/soiadeck-plugins` (planned order: `local-network` first, then `local-llm`), communicate with the host exclusively through declared Manifest v2 capabilities, HTTP/IPC contracts and `/_internal/config`. Never import private internals from `apps/daemon` or `platform/backend`, and never ship unbundled CDN web dependencies.
7. **Deterministic builds**: Packages built by `tools/build_package.py` must be reproducible (stable ordering, normalized timestamps and permissions) so `archive_sha256`, `package_digest` and `manifest_digest` match across builds.
