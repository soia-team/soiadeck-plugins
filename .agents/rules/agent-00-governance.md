---
trigger: always_on
description: Load on every task in the soia-team/soiadeck-plugins repository
---
<!-- 生成物：真源在规则仓 projects/soiadeck-plugins/agent-00-governance.md，改真源勿手改。source-sha256: c785e30211e7d8f54aa6a58b388e0f3c5984139e1e539c26b5e2ce47b42bd5c0 -->

# SoiaDeck Plugins governance and red lines

Language: rules and `AGENTS.md` are English; replies to the user, briefs, reports and commit subjects stay Simplified Chinese, with technical terms, plugin IDs, paths and commands as-is. Code comments, logs and CLI output stay English.

## Roles and limits

1. **Three layers**: Owner (direction, offline signing key custody, release authorization) -> **controller** (reviews PRs, merges `main`, runs offline signing and GitHub Release publishing under Owner authorization) -> **team leads, external partners and executors** (work from briefs on feature branches and submit PRs).
2. **Branch protection is mandatory**: `main` is the protected default branch on `soia-team/soiadeck-plugins` (PR required, at least 1 approving review, stale reviews dismissed, no force-push, no branch deletion). Never push directly to `main`, never self-merge, and never alter GitHub repository or branch protection settings without explicit Owner instruction.
3. **One plugin, one branch, one PR**: Keep each plugin change, migration or tool fix isolated on its own branch (`feat/<plugin-id>-<slug>`, `fix/<plugin-id>-<slug>`, `docs/<slug>`, `chore/<slug>`). Never mix unrelated plugins or version bumps in one PR.
4. **Do not decide above your level**: Escalate schema breaks, trust-tier changes, remote-access requests, third-party dependency requests, public releases and revocations to the controller and Owner. Being asked to audit or explain is not permission to fix.

## Public-repo hygiene

5. **This repository is public**: Never commit local machine paths (`/Users/<name>`), personal usernames, partner real names, internal private repository paths, private task-board identifiers, reference-project names, secrets, tokens or private keys into any tracked file, test fixture or commit message.
6. **Stay in scope and keep clean git hygiene**: Never use `git add -A`, `git commit -a`, `git stash`, `git clean -fdx`, or `git reset --hard`. Commit only exact scoped paths with `git commit --only <files>`. Never edit exported copies under `.agents/rules/` or `.claude/rules/` by hand; edit the rules-repo source of truth and re-export.

## Evidence and delivery

7. **Verify before PR**: Run every mandatory gate in `AGENTS.md` standalone and record raw exit codes. A piped check hides failures; an unverified change is not ready for review.
8. **Delivery report**: Summarize scope, branch and head SHA, commands run with raw exit codes, unverified items and open decisions.
