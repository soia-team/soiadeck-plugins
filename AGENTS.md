# SoiaDeck Official Plugins (`soia-team/soiadeck-plugins`)

`soia-team/soiadeck-plugins` is the public official plugin source, market index and release-tooling repository for SoiaDeck. It hosts official plugin source code under `plugins/`, derived market indexes (`registry.json`, `revocations.json`), official publisher public keys (`keys/`), Manifest v2 JSON schemas mirrored from the SoiaDeck main repository (`schemas/`), and deterministic packaging/verification tools (`tools/`).

## Language

This file and `.agents/rules/` are English. Reply to the user and write briefs, reports, PR descriptions and commit subjects in Simplified Chinese; keep technical terms, plugin IDs, paths and commands in English. Code comments, log messages, CLI output and error messages stay English.

## Repository map

- `plugins/`: official plugin source directories (`plugins/<plugin_id>/soiadeck-plugin.json`; directory name must equal `plugin_id`). Shipped official plugins: `browser-host`, `otlp-exporter`, `theme-pack-official`, `webhook-notify`. Planned migrations from the main repository: `local-network` first, then `local-llm`, plus optional plugins such as `soia-cleaner`.
- `keys/official-publishers.json`: official publisher Ed25519 public keys and 26-character fingerprints (public keys only; never private keys).
- `schemas/`: byte-for-byte mirrors of Manifest v2 and capability schemas from the SoiaDeck main repository, plus registry, revocations and publishers schemas.
- `registry.json` / `registry.json.sig`: derived official plugin catalog index and detached Ed25519 signature.
- `revocations.json` / `revocations.json.sig`: emergency version revocation list and detached signature.
- `tools/`: repository verification (`verify_repo.py`), code comment provenance gate (`check_code_comment_provenance.py`, `code-comment-provenance-baseline.json`), registry generator (`generate_registry.py`), deterministic packager (`build_package.py`), offline signing helper (`sign_release.py`) and dev-only tool dependencies (`requirements-dev.txt`).
- `.agents/rules/`, `.claude/rules/`: exported project rules (source of truth is `projects/soiadeck-plugins/` in the rules repository; never hand-edit).

## Run and verify

Run every command standalone and read its raw exit code (never mask failures with pipes):

```bash
python3 tools/check_code_comment_provenance.py --self-test
python3 tools/check_code_comment_provenance.py
python3 tools/verify_repo.py
python3 tools/generate_registry.py --check
python3 tools/build_package.py --self-test
python3 tools/sign_release.py --self-test
git diff --check
# Build an unsigned plugin archive + to-sign manifest into dist/ (gitignored)
python3 tools/build_package.py --plugin plugins/<plugin_id> --output-dir dist
```

## Never

- **Generate, read, print, commit, log or embed Ed25519 private keys** anywhere in this repository, tests, fixtures or CI workflows. Contributors produce unsigned `.zip` packages and `*.to-sign.json` payloads only; signing happens strictly offline under Owner authorization.
- **Import third-party Python packages under `plugins/*/backend/`**. Plugin backends must use the Python standard library only. `PyNaCl` and `jsonschema` are permitted only in `tools/` (`tools/requirements-dev.txt`).
- **Commit `.zip` archives or `.sig` release binaries to Git history**. Packaged `.zip` and `.sig` files belong exclusively on GitHub Releases (`releases/download/...`).
- **Push directly to `main`, self-merge, or change GitHub repository / branch protection settings**. `main` is protected (PR + approving review required, no force-push, no deletion). Never use `git add -A`, `git commit -a`, `git stash`, `git clean -fdx` or `git reset --hard`; commit exact scoped files with `git commit --only <files>`.
- **Touch protected host ports (`5173, 9333, 21005, 21010, 21011, 21997, 21998, 21999`)**. Never start, stop, kill processes on, or reconfigure these 8 ports (including `21997`, the default direct-remote listener port) during development, testing or verification.
- **Expose remote access or host secrets**. Keep `ingress: "local"` (or omitted), never set `remote_access: true`, keep `memory_limit_mb <= 512`, declare no custom SQL migration hooks (`ADR-0021`), invoke subprocesses only with `shell=False`, and never read host `SOIADECK_*` secrets outside `/_internal/config`.
- **Ship unsafe static assets or unbundled CDN web deps**. SVG files under `plugins/*/assets/` must not contain `<script>`, `javascript:` or inline `on*=` handlers.
- **Commit local machine paths, personal usernames, partner real names, internal private repo paths, private task-board IDs or reference-project names**. This repository is public.
- **Drift `schemas/` from the SoiaDeck main repository or hand-edit `.agents/rules/` / `.claude/rules/`**. Sync schemas byte-for-byte from the main repository and re-export rules from the rules repository.
- **Write provenance comments in code**. Keep comments short, English and why-only (rule `71`): never include internal ticket/task/goal node IDs, batch numbers, plan section references, ruling IDs, dates, change history, or `fixes #xxx` in code comments, docstrings, test names or error messages. Enforce with `tools/check_code_comment_provenance.py` and its ratchet-only baseline `tools/code-comment-provenance-baseline.json`.

## Read before you change

Exported rules live in `.agents/rules/agent-<NN>-*.md` (and `.claude/rules/`):

| Changing | Read first |
|---|---|
| Any task in this repository | `agent-00-governance.md` (always loaded) |
| Keys, security boundaries, manifests, assets, signing | `agent-10-security-signing.md` |
| Plugin code, schemas, built-in plugin migrations (`local-network` -> `local-llm`) | `agent-30-plugin-runtime-deps.md` |
| Gates, registry/revocations, packaging, CI, releases | `agent-50-verification-release.md` |
| Code comments | `agent-71-code-comments.md` |

## Workflow

- **One plugin, one branch, one PR**: branch from `origin/main` (`feat/<plugin-id>-<slug>`, `fix/<plugin-id>-<slug>`, `docs/<slug>`, `chore/<slug>`), pass all five verification commands and CI, then open a PR to `main`.
- **External partners and collaborators**: submit PRs from feature branches; controller reviews and merges. Security-sensitive plugins (`browser-host`, `local-network`, `local-llm`, `soia-cleaner`) require controller review plus independent security review before merge.
- **Release signing**: after PR merge, the controller (under Owner authorization) runs deterministic packaging, offline signing (`tools/sign_release.py --sign`), GitHub Release asset upload, and signed `registry.json` / `registry.json.sig` updates.
