# `soiadeck-acp-hermes-agent`

通过纯声明式 ACP 清单接入 **Hermes** 的官方插件，零第三方代码进入宿主主进程。

## 分类与市场元数据

| 字段 | 当前值（与 `soiadeck-plugin.json` 对齐） |
|---|---|
| `plugin_id` | `soiadeck-acp-hermes-agent` |
| `version` | `0.1.0` |
| `kind` | `product` |
| `category` | `agents` |
| `trust_tier` | `verified-market` |
| `runtime` | `none`（纯声明式 ACP 适配器，无后端进程） |
| `api_version` / `host_api` | `soiadeck.plugin/v2` / `>=0.18.0 <1.0.0` |
| `entrypoints` | `backend`: `""`；`web`: `""` |
| `storage.namespace` / `blob_classes` | `soiadeck-acp-hermes-agent` / `[]` |
| `display_name_key` | `plugins.agent_hermes.title` |
| `description_key` | `plugins.agent_hermes.description` |
| `display_name` | `zh-CN`：Hermes ACP 适配器；`en-US`：Hermes ACP Adapter |
| `summary` | `zh-CN`：通过声明式 ACP 清单接入 Hermes，零第三方代码进入宿主主进程。；`en-US`：Declarative ACP adapter connecting Hermes with no third-party code in the host daemon. |
| `contributions` | `soiadeck-acp-hermes-agent.acp.hermes`（`acp_agent_adapter`，`resource_id`: `soiadeck-acp-hermes-agent.hermes`，`agent_id`: `hermes`） |
| 能力与接口声明 | `provides`: `[]`；`required_platform_capabilities`: `[]`；`interfaces`: `[]`；`settings_schema`: 空对象 |
| 发布状态 | 源码就绪（`release-metadata.json` 中 `versions: []`，待离线签发首版 Release 后进入 `registry.json`） |

## 前置条件、启动与认证

信息与 `agents/hermes/agent-manifest.json` 保持一致：

- **支持级别 / 接入方式**：`experimental` / `integrated_harness`（`driver`: `acp`，`channel`: `acp`）
- **最低版本 / 已验证版本**：`min_version`: `0.20.0`；`verified_versions`: `0.20.0`
- **安装方式**：官方仓库：<https://github.com/NousResearch/hermes-agent>（`ways: []`，需按官方文档预装 CLI）
- **启动命令**：`hermes acp`（工作目录模式：`session_working_directory`）
- **认证模式 / 登录命令**：`provider_keys` / `hermes login`
- **已声明主要能力**：支持 `subagents`、`compact`、`steer`、`usage: "context"`、`usage_context: "turn_end"`、`list_models`、`stream_granularity: "message"`、`approvals: "native"`、`diffs: "agent_reported"`、`resume`、`plan`、`images`、`effort_locked_by_agent`、`session_permission_change`、`permission_modes_facade`（默认档 `hermes:default`，可选 `hermes:default` / `hermes:accept_edits` / `hermes:dont_ask` / `hermes:full-access`）；`rewind`、`cost`、`balance`、`quota_probe`、`subscription_chip` 当前为 `false`

## 安全与校验边界

- `runtime: "none"` 且 `interfaces: []`，不在宿主进程内执行第三方 Python 代码，也不暴露 HTTP 接口。
- 宿主通过 `contributions[0].manifest_sha256` 对 `agents/hermes/agent-manifest.json` 执行 SHA-256 校验后加载；修改 `agent-manifest.json` 时必须同步更新该摘要。
- 包内仅随附 `zh-CN` 与 `en-US` 双语文案（`locales/zh-CN.json`、`locales/en-US.json`）；历史键名 `plugins.agent_hermes.*` 为宿主现行兼容契约，需与宿主联动调整。
