---
trigger: model_decision
description: Load when writing or editing comments in plugin code, tools or tests
---
<!-- 生成物：真源在规则仓 projects/soiadeck-plugins/agent-71-code-comments.md，改真源勿手改。source-sha256: 04ec395a1ed4383cc2f3f53c40b4d5401295f845712afd90b20869b89545a2e0 -->

# SoiaDeck Plugins code comment rules

1. **Why, not what or history**: Write short English comments (1-2 lines) only when the reason, security invariant or protocol constraint is not obvious from the code itself.
2. **No provenance comments**: Never write task IDs, goal node IDs, PR numbers, dates, Owner rulings, prototype references or change history in code comments. Put rationale and history in commit messages, PR descriptions or docs.
3. **No commented-out dead code**: Remove obsolete code instead of commenting it out.
