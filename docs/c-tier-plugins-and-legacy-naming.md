# C 档 4 款插件分类对齐与旧命名兼容层清理预备

> 本文档为只读核查与清理预备说明，不修改任何插件运行代码、Manifest、发布签名或生产兼容分支。所有引用位置与行数均来自静态检索结果（核查基线：`soiadeck-plugins @ 8acc0b1`、`soiadeck @ cc7e88a8c8`、`soiadeck-docs @ 7ebc9e897`）。

---

## 1. C 档 4 款插件分类与元数据对齐总表

四款 C 档插件均已列入 `tools/verify_repo.py` 的受控历史白名单 `LEGACY_PLUGIN_ID_ALLOWLIST`，且均已上架 `registry.json`（均归属 `category: "tools"`）。

| `plugin_id` | `category` | 源码版本 / 已发版最新 | `runtime` / `trust_tier` / 内存上限 | `host_api` / `web_protocol` | `entrypoints` | `storage.namespace` / `blob_classes` | 声明统计（接口 / `provides` / `req_plat` / `contributions` / 通知） | `display_name_key` / `description_key` | 命名策略 |
|---|---|---|---|---|---|---|---|---|---|
| `browser-host` | `tools` | `0.1.6` / `0.1.5`（已发 `0.1.0`–`0.1.5`） | `subprocess` / `verified-market` / `384 MB` | `>=0.18.0 <1.0.0` / 无 | `backend`: `backend/main.py`；`web`: `""` | `browser-host` / `profiles`, `downloads` | `16`（4 `GET` / 12 `POST`） / `4` / `1` / `4` / `1`（`browser-host.takeover-required`） | `plugins.browser_host.title` / `plugins.browser_host.description` | **暂维持短 ID**（强耦合宿主 `BROWSER_HOST_PLUGIN_ID` 与已发布 6 个版本归档） |
| `ios-simulator` | `tools` | `0.1.1` / `0.1.0` | `subprocess` / `verified-market` / `384 MB` | `>=0.20.0 <1.0.0` / `1` | `backend`: `backend/main.py`；`web`: `web/dist/index.js` | `ios-simulator` / `captures`, `recordings` | `13`（7 `GET` / 6 `POST`） / `4` / `1` / `3` / `1`（`ios-simulator.takeover-required`） | `plugins.ios_simulator.title` / `plugins.ios_simulator.description` | **暂维持短 ID**（强耦合宿主 `IOS_SIMULATOR_PLUGIN_ID` 与已发布归档） |
| `local-llm` | `tools` | `0.1.3` / `0.1.2`（已发 `0.1.0`–`0.1.2`） | `subprocess` / `verified-market` / `256 MB` | `>=0.20.0 <1.0.0` / `1` | `backend`: `backend/main.py`；`web`: `web/dist/index.js` | `local-llm` / `model-artifact` | `40`（22 `GET` / 18 `POST`） / `1`（`model.catalog:read@1`） / `8` / `3`（`health_card`, `route`, `navigation`） / `0` | `plugins.local_llm.title` / `plugins.local_llm.description` | **暂维持短 ID**（强耦合 `DATABASE_BACKED_PLUGIN_IDS`、`context-policy.json`、`config_store.py` 与 `plugin.db` 历史布局） |
| `local-network` | `tools` | `0.2.1` / `0.2.0` | `subprocess` / `verified-market` / `128 MB` | `>=0.20.0 <1.0.0` / `1` | `backend`: `backend/main.py`；`web`: `web/dist/index.js` | `local-network` / `network-snapshot` | `6`（6 `GET`） / `1`（`network.health:read@1`） / `0` / `4`（`health_card`, `settings`, `route`, `navigation`） / `0` | `plugins.local_network.title` / `plugins.local_network.description` | **暂维持短 ID**（强耦合 `DATABASE_BACKED_PLUGIN_IDS`、`context-policy.json`、`config_store.py` 与已发布归档） |

### 1.1 C 档 4 款插件双语 `display_name` 与 `summary`（与 `soiadeck-plugin.json` 逐字对齐）

| `plugin_id` | `display_name["zh-CN"]` | `display_name["en-US"]` | `summary["zh-CN"]` | `summary["en-US"]` |
|---|---|---|---|---|
| `browser-host` | 受管浏览器引擎 | Managed Browser Engine | 基于匿名管道 CDP 的受管浏览器运行时，提供 MCP 工具集、安全隔离与人工接管屏障。 | Managed anonymous-pipe CDP browser runtime with MCP tools, security guards, and human takeover. |
| `ios-simulator` | iOS 模拟器 | iOS Simulator | 基于 xcrun simctl 的 iOS 模拟器作业台面板，支持实时画面流、截图录屏、MCP 与人工接管。 | macOS xcrun simctl workspace panel with live frames, captures, MCP tools, and human takeover. |
| `local-llm` | 本机模型 | Local Models | 查看、下载并运行本机模型，管理推理引擎并通过本地网关提供给各家 Agent。 | Browse, download, and run local models, manage inference engines, and serve a local agent gateway. |
| `local-network` | 本地网络监控 | Local Network Monitor | 提供只读的网卡收发速率采样、外网连通性探测与按应用流量统计。 | Provides read-only interface throughput sampling, connectivity probes, and per-app traffic stats. |

### 1.2 C 档 4 款插件宿主耦合锚点（`soiadeck` 只读核查）

| `plugin_id` | 宿主耦合位置 | 作用 |
|---|---|---|
| `browser-host` | `platform/backend/soiadeck_platform/plugin_runtime/service/subprocess_env.py:30` | `BROWSER_HOST_PLUGIN_ID`（受限 UDS socket、bridge token 与 agent 工具开关） |
| `browser-host` | `platform/backend/soiadeck_platform/plugin_runtime/service/process_handover.py:142` | 交接校验返回 `(socket_path, bridge_token, runtime_dir)` |
| `browser-host` | `apps/web/src/pages/PluginHome/model.ts:227,237,244,251,258,269`、`PluginOverviewCards.tsx:314,361` | 图标、官方 i18n 键映射、分类集合与使用指引预设 |
| `ios-simulator` | `platform/backend/soiadeck_platform/plugin_runtime/service/subprocess_env.py:33` | `IOS_SIMULATOR_PLUGIN_ID`（受限进程环境与 UDS） |
| `ios-simulator` | `apps/web/src/pages/PluginHome/model.ts:270` | `MARKET_TOOL_PLUGIN_IDS` 兜底分类（缺失图标、名称键与使用指引预设） |
| `local-llm` | `platform/backend/soiadeck_platform/plugin_runtime/ports/config_store.py:6`、`adapters/config_store.py:26`、`adapters/persistence/config_payload_repository.py:9`、`adapters/plugin_catalog_model.py:94`、`contracts/context-policy.json:17`、`service/health_monitor.py:29` | 数据库配置存储、目录短名映射、上下文权限策略与健康监控 |
| `local-llm` | `apps/web/src/pages/PluginHome/model.ts:267`、`PluginOverviewCards.tsx:334` | `MARKET_TOOL_PLUGIN_IDS` 兜底分类与使用指引预设 |
| `local-network` | `platform/backend/soiadeck_platform/plugin_runtime/ports/config_store.py:6`、`adapters/config_store.py:27`、`adapters/persistence/config_payload_repository.py:10`、`adapters/plugin_catalog_model.py:95`、`contracts/context-policy.json:13` | 数据库配置存储、目录短名映射与上下文权限策略 |
| `local-network` | `apps/web/src/pages/PluginHome/model.ts:268`、`PluginOverviewCards.tsx:344` | `MARKET_TOOL_PLUGIN_IDS` 兜底分类与使用指引预设 |

> 迁移方向结论：4 款 C 档插件短期内**维持短 ID 白名单**，不建议在无宿主跨仓迁移方案前强改目录或 `plugin_id`。未来若需迁入四段命名（如 `<domain>-<category>-<object>-<form>`），须先完成 §5 Phase 4 的前置条件。

---

## 2. 双语与五语种目录差异清单

### 2.1 支持语种覆盖差异

- **桌面主仓（`soiadeck`）支持 5 语种**：`zh-CN`、`en-US`、`ja-JP`、`zh-TW`、`de-DE`（`apps/web/src/app/i18n/domains/plugin-home/*.json`）。
- **官方插件仓（`soiadeck-plugins`）现行仅要求并声明 2 语种**：`zh-CN`、`en-US`（`tools/verify_repo.py` `REQUIRED_LOCALE_KEYS` 与全部 17 款插件的 `soiadeck-plugin.json` `locales.supported_locales`）。
- **回退行为**：`soiadeck` 的 `apps/web/src/pages/PluginHome/model.ts` 中 `resolveMarketDisplayName` / `resolveMarketSummary` 优先读取市场索引显式 `display_name` / `summary`，`pickLocalizedText` 按 `[locale, "en-US", "zh-CN"]` 顺序回退。因此当插件仅提供中英显式文本时，`ja-JP`、`zh-TW`、`de-DE` 界面下市场卡片会直接展示 **`en-US` 显式文本**，而不会读取宿主 5 语种词表中的本地化译文。

### 2.2 C 档 4 款插件词条逐项差异

| `plugin_id` | Manifest `display_name` vs 包内 `locales/*.json` 标题 | Manifest `summary` vs 包内 `locales/*.json` 描述 | 宿主 `plugin-home/*.json`（5 语种）现状 |
|---|---|---|---|
| `browser-host` | 中英文均一致 | **不一致**：`locales` 含 `(--remote-debugging-pipe)` 与「作业台浏览器托管 / SSRF/DNS-rebinding guard」等更长技术表述，`summary` 为精简市场文案 | 5 语种均有 `platform.plugin-home.official.browser-host.{title,description}`，但中文标题为「浏览器」（Manifest 为「受管浏览器引擎」），描述亦更简短 |
| `ios-simulator` | 中英文均一致 | **不一致**：`locales` 多出「macOS」「单设备会话互斥」「SSE / fail-closed」等细节 | **全部 5 语种均缺失** `official.ios-simulator.*` 与 `name.ios-simulator`，且 `model.ts` 缺失图标与名称键映射（回退为默认 `plug` 图标），`PluginOverviewCards.tsx` 缺失使用指引预设 |
| `local-llm` | 中英文均一致 | **轻微措辞差异**：`summary` 用「本机模型 / 并运行 / 提供给」，`locales` 用「这台电脑上的模型 / 和运行 / 给各家 Agent 提供」 | 5 语种仅有 `platform.plugin-home.name.local-llm`（`zh-CN`:「本地 LLM」、`en-US`:「Local LLM」、`ja-JP`:「ローカル LLM」、`zh-TW`:「本機 LLM」、`de-DE`:「Lokales LLM」），**无** `official.local-llm.*` 与 `OFFICIAL_PLUGIN_NAME_KEYS["plugins.local_llm.title"]` 映射 |
| `local-network` | 中英文均一致 | **不一致**：`locales` 额外含括号/后缀运行边界说明（如「纯标准库子进程运行，仅限本机访问，不读取宿主凭据」 / `in an isolated stdlib-only subprocess (local ingress only)`） | 5 语种仅有 `platform.plugin-home.name.local-network`（`zh-CN`:「AI 网络」、`en-US`:「AI network」、`ja-JP`:「AI ネットワーク」、`zh-TW`:「AI 網路」、`de-DE`:「KI-Netzwerk」），**无** `official.local-network.*` 与 `OFFICIAL_PLUGIN_NAME_KEYS["plugins.local_network.title"]` 映射 |

### 2.3 13 款已四段命名插件的遗留键名说明

尽管 13 款插件目录与 `plugin_id` 已完成四段命名，其 `soiadeck-plugin.json` 中的 `display_name_key` 与 `description_key` 仍沿用旧下划线键名：

- 10 款 ACP Agent 插件：`plugins.agent_<name>.{title,description}`（如 `plugins.agent_copilot.title`、`plugins.agent_si.title`）；
- `soiadeck-notify-webhook-plugin`：`plugins.webhook_notify.{title,description}`；
- `soiadeck-ops-otlp-plugin`：`plugins.otlp_exporter.{title,description}`；
- `soiadeck-theme-official-pack`：`plugins.theme_pack_official.{title,description}`。

这些旧键目前仍与 `soiadeck` `apps/web/src/pages/PluginHome/model.ts` 中的 `OFFICIAL_PLUGIN_NAME_KEYS` / `OFFICIAL_PLUGIN_DESCRIPTION_KEYS` 及 `bundled_market/registry.json` 耦合，属于**不可单方面删除**的现行兼容契约。

---

## 3. 旧命名映射关系总表

| 旧 ID / 历史别名 | 现行四段 `plugin_id` | 分类 `category` | 备注 |
|---|---|---|---|
| `agent-copilot` | `soiadeck-acp-copilot-agent` | `agents` | `runtime: "none"`，源码就绪待发版 |
| `agent-cursor` | `soiadeck-acp-cursor-agent` | `agents` | `runtime: "none"`，源码就绪待发版 |
| `agent-gemini` | `soiadeck-acp-gemini-agent` | `agents` | `runtime: "none"`（含 IPC worker），源码就绪待发版 |
| `agent-grok` | `soiadeck-acp-grok-agent` | `agents` | `runtime: "none"`（含 IPC worker），源码就绪待发版 |
| `agent-hermes` | `soiadeck-acp-hermes-agent` | `agents` | `runtime: "none"`，源码就绪待发版 |
| `agent-kimi` | `soiadeck-acp-kimi-agent` | `agents` | `runtime: "none"`（含 IPC worker），源码就绪待发版 |
| `agent-opencode` | `soiadeck-acp-opencode-agent` | `agents` | `runtime: "none"`（含 IPC worker），源码就绪待发版 |
| `agent-qoder` | `soiadeck-acp-qoder-agent` | `agents` | `runtime: "none"`（含 IPC worker），源码就绪待发版 |
| `agent-qwen` | `soiadeck-acp-qwen-agent` | `agents` | `runtime: "none"`（含 IPC worker），源码就绪待发版 |
| `agent-si` | `soiadeck-acp-si-agent` | `agents` | `runtime: "none"`，源码就绪待发版 |
| `theme-pack-official` | `soiadeck-theme-official-pack` | `themes` | `runtime: "none"`，旧包仍位于宿主 `bundled_market/registry.json` |
| `webhook-notify`（更早别称 `webhook-notifier`） | `soiadeck-notify-webhook-plugin` | `notify` | `runtime: "subprocess"`，旧包仍位于宿主 `bundled_market/registry.json` |
| `otlp-exporter`（更早别称 `otel-exporter`） | `soiadeck-ops-otlp-plugin` | `tools` | `runtime: "subprocess"`，旧包仍位于宿主 `bundled_market/registry.json` |

---

## 4. 跨仓旧命名兼容层引用清单

风险等级定义：
- **不可删（线上兼容/契约）**：仍被已发布签名包、宿主运行时路由/策略/鉴权表、配置/翻译映射或市场回退逻辑使用。
- **暂留（测试/门禁）**：验证新旧 ID 兼容或写操作白名单的测试与门禁脚本，须随运行时兼容下线同步迁移。
- **低风险可清理（文档/历史残留）**：README 说明、历史归档或已失效别名文本，无运行时依赖。

### 4.1 本仓（`soiadeck-plugins`）

| 文件路径 | 行号 | 命中符号 / 内容 | 分类与风险 | 处置建议 |
|---|---|---|---|---|
| `tools/verify_repo.py` | 78, 272, 276, 694–697 | `LEGACY_PLUGIN_ID_ALLOWLIST` 及负向自测样例（`agent-si`, `webhook-notify`, `otlp-exporter`, `theme-pack-official`） | 暂留（门禁） | **保留**：确保历史旧 ID 不会被误重新引入，白名单仅在 C 档迁移完毕后收缩 |
| `README.md` | 40 | `LEGACY_PLUGIN_ID_ALLOWLIST` 说明 | 低风险可清理（文档） | 已在本次同步指向本文档；长期随白名单变化更新 |
| `AGENTS.md` | 11 | 提及 `otlp-exporter`、`theme-pack-official`、`webhook-notify` 为已上架插件 | 低风险可清理（文档残留） | 本单不越界修改治理文件；建议后续独立 `docs/` PR 同步为现行 4 + 13 结构 |
| `plugins/README.md` | 原 22–24 | 原骨架说明含 `theme-pack-official`、`otel-exporter`、`webhook-notifier` 与历史编号 | 低风险可清理（文档残留） | **已在本单清理对齐** |
| `plugins/soiadeck-notify-webhook-plugin/soiadeck-plugin.json`、`locales/*.json` | 8–9 / 2–3 | `plugins.webhook_notify.{title,description}` | 不可删（契约） | 需与宿主 `OFFICIAL_PLUGIN_NAME_KEYS` 联动变更并升插件版本后调整 |
| `plugins/soiadeck-ops-otlp-plugin/soiadeck-plugin.json`、`locales/*.json` | 8–9 / 2–3 | `plugins.otlp_exporter.{title,description}` | 不可删（契约） | 同上 |
| `plugins/soiadeck-theme-official-pack/soiadeck-plugin.json`、`locales/*.json` | 8–9 / 2–3 | `plugins.theme_pack_official.{title,description}` | 不可删（契约） | 同上 |
| `plugins/soiadeck-acp-*-agent/soiadeck-plugin.json`、`locales/*.json` | 各文件 `display_name_key`/`description_key` | `plugins.agent_*.{title,description}` | 不可删（契约） | 同上，若统一键名须 10 款同步升版本重签 |

### 4.2 桌面主仓（`soiadeck`，只读核查）

| 文件路径 | 行号 | 命中符号 / 内容 | 分类与风险 | 处置建议 |
|---|---|---|---|---|
| `platform/backend/soiadeck_platform/plugin_runtime/bundled_market/registry.json` | 76, 80–81, 102, 106–107, 127, 131–132 | 已签名内嵌索引仍收录 `otlp-exporter@0.1.0`、`theme-pack-official@0.1.0`、`webhook-notify@0.1.0` | **不可删（线上兼容/签名产物）** | 仅能随四段命名首版正式签发后，由主仓同步更新 `bundled_market/`（`registry.json` + `.sig` + `revocations.json`）替换 |
| `apps/daemon/soiadeck_daemon/http/requests/write_action_table.py` | 271 | `"otlp-exporter.flush"`（与 272 行 `"soiadeck-ops-otlp-plugin.flush"` 并列） | **不可删（线上兼容）** | 旧版 `otlp-exporter` 停用并完成升级窗口后方可移除 |
| `apps/web/src/pages/PluginHome/model.ts` | 228, 230, 232, 238, 240, 242, 245–247, 252, 254, 256, 259–261, 271, 275, 278–279, 295–296 | `OFFICIAL_PLUGIN_ICONS`、`OFFICIAL_PLUGIN_NAME_KEYS`、`OFFICIAL_PLUGIN_DESCRIPTION_KEYS`、`MARKET_TOOL_PLUGIN_IDS`、`MARKET_NOTIFY_PLUGIN_IDS`、`startsWith("agent-")`、`startsWith("theme-pack-")` | **不可删（线上兼容）** | 依赖 `bundled_market` 旧包与未升级用户已安装旧包；须在旧版退场窗口后分批删除 |
| `apps/web/src/pages/PluginHome/plugin-schema-i18n.ts` | 15, 30, 59, 60, 62–64, 67–68, 70–71, 77–78 | `PLUGIN_FIELD_KEY_PREFIXES`、`SCHEMA_GUIDE_SPECS` 与 `PLUGIN_SCHEMA_ALIAS`（新 ID → 旧 ID 映射） | **不可删（线上兼容）** | 现行四段命名插件仍通过 `PLUGIN_SCHEMA_ALIAS` 复用旧 `settings.schema.{webhook-notify,otlp-exporter}.*` 译文，删前须先复制/迁移至新键名 |
| `apps/web/src/pages/PluginHome/PluginOverviewCards.tsx` | 308, 310, 312 | `GUIDE_PRESETS` 中 `theme-pack-official`、`webhook-notify`、`otlp-exporter` 别名 | **不可删（线上兼容）** | 与 `model.ts` 同步下线 |
| `apps/web/src/app/i18n/domains/plugin-home/{zh-CN,en-US,ja-JP,zh-TW,de-DE}.json` | 各文件 51 条键（`otlp-exporter`: 2 official + 15 settings；`webhook-notify`: 2 official + 30 settings；`theme-pack-official`: 2 official） | `platform.plugin-home.official.*` 与 `platform.plugin-home.settings.schema.*`（5 语种合计 255 条键） | **不可删（线上兼容）** | 被 `model.ts` 与 `plugin-schema-i18n.ts`（含四段命名别名）实时引用 |
| `tools/gates/check_write_action_table.py` | 28–30, 176 | `RENAMED_PLUGIN_ID_ALIASES`（3 组旧→新映射）及自测断言 `otlp-exporter.flush` | 暂留（门禁） | 须与 `write_action_table.py` 与 `bundled_market/registry.json` 同步调整 |
| `tests/agentic-e2e/tests/plugin-center-ui.e2e.ts` | 36 处行引用 | `webhook-notify` 安装/配置/UI 测试 | 暂留（测试） | 四段命名首版上架后迁移为 `soiadeck-notify-webhook-plugin` |
| `tests/agentic-e2e/tests/plugin-market-categories.e2e.ts` | 18 处行引用 | 多分类与新旧 ID 兼容展示 E2E（含 `otlp-exporter`、`theme-pack-official`、`webhook-notify`） | 暂留（测试） | 保留兼容用例直至线上兼容分支正式下线 |
| `tests/agentic-e2e/tests/request-origin-777-1982-support/verdicts.py` | 224 | `"otlp_flush": ("otlp-exporter.flush", "/api/plugins/otlp-exporter/flush", {})` | 暂留（测试） | 随 `write_action_table.py` 旧路由退场迁至 `soiadeck-ops-otlp-plugin.flush` |
| `README.md`、`README.en.md` | 151 | 外部插件仓说明列举 `otlp-exporter`、`theme-pack-official`、`webhook-notify` | 低风险可清理（文档残留） | 可随时在主仓文档 PR 中更新为现行四段命名与 4 款上架说明 |

### 4.3 文档仓（`soiadeck-docs`，只读核查）

| 目录 / 文件范围 | 精确命中统计 | 内容性质 | 分类与风险 | 处置建议 |
|---|---|---|---|---|
| `design/ui-redesign/src/`（任务分配与历史简报目录） | 9 个文件（含 `theme-pack-official`、`webhook-notify`、`otlp-exporter`、`agent-si`） | 历史派单/验收记录 | 低风险（历史归档） | **保持不动**（审计留痕，不改写历史结论） |
| `goals/nodes/`（目标节点归档目录） | 3 个文件（含 `theme-pack-official`、`webhook-notify`、`otlp-exporter`） | 历史节点记录 | 低风险（历史归档） | **保持不动** |
| `reviews/e2e-prune-delete-20261215.md`、`reviews/e2e-value-audit-20261215.{md,csv}` | 多处复合文件名（如 `market-plugin-webhook-notify-777-918.e2e.ts`、`otlp-exporter-777-917.e2e.ts`） | 历史 E2E 审计报告 | 低风险（历史归档） | **保持不动**；后续新增评审文档统一使用新四段命名 |

> 注：静态检索时已通过词边界排除误报（如 `workbench-home-local-llm.e2e.ts` 中的测试 ID `agent-picker-agent-kimi` 以及文档中的 `subagent-sidebar` 子串、以及独立扩展包 `soiadeck-acp-extension-dsh-js`）。

---

## 5. 分阶段清理顺序、前置条件与回滚策略

| 阶段 | 范围 | 前置条件 | 验证与验收 | 回滚策略 |
|---|---|---|---|---|
| **Phase 0：冻结与观测（当前）** | 维持线上兼容层零删除；仅补齐文档、对齐 C 档插件 README 与引用清单 | 无 | `python3 tools/verify_repo.py`、`git diff --check`、跨仓引用核对全绿 | 纯文档回滚（`git revert` 对应文档提交） |
| **Phase 1：低风险文档残留清理** | 清理 `soiadeck-plugins/AGENTS.md:11` 与 `soiadeck/README{,.en}.md:151` 的旧名列表；在 `soiadeck` 补齐 `ios-simulator` 图标/5 语种名称键与 `local-llm`/`local-network` 官方说明键 | 主仓与插件仓分别独立 PR，经 CI 与复审 | 文档门禁与引用检查通过，插件市场 UI 5 语种核验无缺失键 | 回滚对应文档/i18n PR，不影响包签名与运行态 |
| **Phase 2：13 款四段命名首版上线与测试迁移** | 1）离线签发 13 款四段命名首版 Release 并写入 `registry.json`；2）同步 `soiadeck` `bundled_market/`；3）迁移 `plugin-center-ui.e2e.ts`、`verdicts.py` 指向新 ID（暂保留 `plugin-market-categories.e2e.ts` 兼容断言） | Owner 授权离线签名并完成发版上线顺序（先发新应用，再切线上市场） | 端到端安装/启停/配置/分类筛选 E2E 全绿，零旧包安装失败告警 | 保留 `bundled_market` 上一版本索引与旧 Release 资产，异常时回切 `registry.json` 与 `.sig` |
| **Phase 3：兼容映射与旧键退场** | 1）把 `plugin-schema-i18n.ts` 与 5 语种词表从旧键迁移至新键（或改为优先读插件包内 Schema 描述）；2）移除 `write_action_table.py` 中 `otlp-exporter.flush`、`check_write_action_table.py` 旧映射；3）清理 `model.ts`、`PluginOverviewCards.tsx` 中的旧 ID 条目与 `startsWith("agent-")` / `startsWith("theme-pack-")` 分支；4）按需分批更新 13 款插件 `display_name_key`/`description_key` 并升版本重签 | 1）至少经过 1–2 个完整桌面版本升级窗口；2）确认无旧 ID 在线安装活跃度或提供显式迁移提示；3）发布撤回/迁移公告 | `check_write_action_table.py`、插件市场分类/搜索/设置 E2E、旧配置迁移负测全绿 | 保留独立兼容回滚分支与旧译文键一个补丁周期；发现旧版用户受损立即 revert Phase 3 提交重发 |
| **Phase 4：C 档 4 款插件命名裁决（远期独立专题）** | 评估 `browser-host`、`ios-simulator`、`local-llm`、`local-network` 是否迁入四段命名或永久保留短 ID | 1）完成宿主 `DATABASE_BACKED_PLUGIN_IDS`、`context-policy.json`、`config_store.py`、`BROWSER_HOST_PLUGIN_ID`、`IOS_SIMULATOR_PLUGIN_ID` 解耦与数据目录/SQLite 迁移设计；2）通过独立安全复核与 Owner 批准 | 全链路数据无损迁移演练、双 ID 过渡期回滚演练与安全双审 | 严禁原地重命名目录；采用双轨过渡包与不可变旧版本回退 |
