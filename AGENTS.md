# AGENTS.md — `soia-team/soiadeck-plugins`

## Language

- Replies to the user, briefs, reports, and commit subjects MUST be in **Simplified Chinese**, keeping technical terms, file paths, identifiers, and commands in English.
- Log messages, CLI output, code comments, and error messages MUST be in **English**.

## Hard Red Lines (Never Violate)

1. **Private Key Boundary**:
   - NEVER generate, hold, commit, log, or embed Ed25519 private keys in this repository, tests, fixtures, or CI workflows.
   - Owner generates and holds the official Ed25519 private keypair strictly offline.
   - `keys/official-publishers.json` may contain ONLY public keys, key IDs, statuses, and 26-character fingerprints.
   - AI contributors produce unsigned packages (`.zip`) and unsigned to-sign manifests (`*.to-sign.json`) only.
2. **Pure Standard Library for Plugin Backends**:
   - All code under `plugins/*/backend/` MUST use **Python standard library only**.
   - Third-party dependencies (`PyNaCl`, `requests`, `jsonschema`, etc.) are strictly forbidden in `plugins/`.
   - `PyNaCl` is permitted ONLY in `tools/` release/verification scripts (and must be verified via `tools/requirements-dev.txt`).
   - Always invoke subprocesses with `shell=False` (or avoid subprocess execution completely) and NEVER read or forward host `SOIADECK_*` secrets except explicitly declared settings passed over `/_internal/config`.
3. **No Binary `.zip` in Git History**:
   - Built `.zip` packages and `.sig` files belong exclusively on GitHub Releases (`releases/download/...`), never committed to Git.
4. **Manifest v2 & Security Compliance**:
   - `plugins/<plugin_id>/soiadeck-plugin.json` directory name MUST equal `manifest["plugin_id"]`.
   - Must validate cleanly against `schemas/plugin-manifest-v2.schema.json`.
   - Phase 1/2 official plugins MUST keep `ingress: "local"` (or omit `ingress`), NEVER set `remote_access: true`, declare `memory_limit_mb <= 512`, and declare no custom SQL migration hooks (`ADR-0021`).
   - Static SVG assets under `plugins/*/assets/` MUST NOT contain `<script>`, `javascript:`, or inline `on*=` event attributes.
5. **Git & Repository Governance**:
   - One plugin = one branch + one Pull Request. NEVER push directly to `main`.
   - NEVER modify GitHub repository settings (branch protection is configured by the Owner directly).
   - Security-sensitive plugins (such as `browser-host`) require controller review before merge.
   - NEVER commit local machine home paths or developer usernames.
6. **Schema Mirror Discipline**:
   - `schemas/plugin-manifest-v2.schema.json` and `schemas/capability-descriptor.schema.json` MUST remain byte-for-byte synchronized with SoiaDeck main repository `platform/backend/soiadeck_platform/plugin_runtime/contracts/schemas/`.

## Mandatory Pre-PR Verification

Run every command standalone and ensure exit code `0`:

```bash
python3 tools/verify_repo.py
python3 tools/generate_registry.py --check
python3 tools/build_package.py --self-test
python3 tools/sign_release.py --self-test
git diff --check
```
