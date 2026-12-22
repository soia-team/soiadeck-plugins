---
trigger: model_decision
description: Load when running gates, packaging plugins, updating registry/revocations or releasing
---
<!-- 生成物：真源在规则仓 projects/soiadeck-plugins/agent-50-verification-release.md，改真源勿手改。source-sha256: 8ab5eeeed80f3b2be6fa8b18e5bb0973034d1655b2ae7006cf0f380ef31ca731 -->

# SoiaDeck Plugins verification and release gates

## Mandatory pre-PR checks

1. **Run every gate standalone and check its raw exit code** (never pipe through `head`, `tail` or `grep` in a way that masks non-zero exit codes):
   - `python3 tools/verify_repo.py`
   - `python3 tools/generate_registry.py --check`
   - `python3 tools/build_package.py --self-test`
   - `python3 tools/sign_release.py --self-test`
   - `git diff --check`
2. **Never weaken gates**: Do not raise error baselines, bypass AST stdlib checks, skip schema validation or delete assertions to get green. Fix the plugin or tool code.
3. **Derived index discipline**: Never hand-edit hashes or version entries in `registry.json` without regenerating and verifying with `tools/generate_registry.py --check`.

## Packaging and release workflow

4. **Packaging a plugin**: Build unsigned artifacts into a local ignored `dist/` directory via `python3 tools/build_package.py --plugin plugins/<plugin_id> --output-dir dist` and inspect both the `.zip` archive and `.to-sign.json` manifest before requesting signing.
5. **Release and revocation authority**: Only the controller (with Owner authorization) signs releases via `tools/sign_release.py --sign`, uploads `.zip` and `.sig` to GitHub Releases, updates `registry.json` / `registry.json.sig`, or appends emergency entries to `revocations.json` / `revocations.json.sig`.
6. **CI parity**: Every PR to `main` must pass `.github/workflows/ci.yml` cleanly before approval and merge.
