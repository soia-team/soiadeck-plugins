# `soiadeck-acp-si-agent`

通过纯声明式 ACP 清单接入 **SoiaCode (`si --mode acp`)** 的官方样板插件，零第三方代码进入宿主主进程。

## 分类与市场元数据

| 字段 | 当前值（与 `soiadeck-plugin.json` 对齐） |
|---|---|
| `plugin_id` | `soiadeck-acp-si-agent` |
| `version` | `0.1.2` |
| `kind` | `product` |
| `category` | `agents` |
| `trust_tier` | `verified-market` |
| `runtime` | `none`（纯声明式 ACP 适配器，无后端进程） |
| `api_version` / `host_api` | `soiadeck.plugin/v2` / `>=0.18.0 <1.0.0` |
| `entrypoints` | `backend`: `""`；`web`: `""` |
| `storage.namespace` / `blob_classes` | `soiadeck-acp-si-agent` / `[]` |
| `display_name_key` | `plugins.agent_si.title` |
| `description_key` | `plugins.agent_si.description` |
| `display_name` | `zh-CN`：SoiaCode (si) ACP 适配器；`en-US`：SoiaCode (si) ACP Adapter |
| `summary` | `zh-CN`：通过声明式 ACP 清单接入 SoiaCode (si --mode acp)，零第三方代码进入宿主主进程。；`en-US`：Declarative ACP adapter connecting SoiaCode (si --mode acp) with no third-party code in the host daemon. |
| `contributions` | `soiadeck-acp-si-agent.acp.si`（`acp_agent_adapter`，`resource_id`: `soiadeck-acp-si-agent.si`，`agent_id`: `si`） |
| 静态资源 | `assets/si-icon.svg`（纯矢量图标，无脚本与内联事件） |
| 能力与接口声明 | `provides`: `[]`；`required_platform_capabilities`: `[]`；`interfaces`: `[]`；`settings_schema`: 空对象 |
| 发布状态 | 源码就绪（`release-metadata.json` 中 `versions: []`，待离线签发首版 Release 后进入 `registry.json`） |

## 前置条件、启动与认证

信息与 `agents/si/agent-manifest.json` 保持一致：

- **支持级别 / 接入方式**：`experimental` / `subscription_cli`（`driver`: `acp`，`channel`: `acp`，`distribution`: `binary`）
- **最低版本 / 已验证版本**：`min_version` / `verified_versions`: `0.0.2-alpha.0.dev.20261228.3`（`protocolVersion: 1`）
- **启动方式**：`si --mode acp`（stdio 换行分隔 JSON-RPC 2.0 ACP；不接受 `-C`，`cwd` 通过 `session/new` 传入）
- **隔离变量**：`SOIACODE_HOME`（会话、配置、审计目录完全隔离，不读取宿主私密目录）
- **认证探测 / 登录命令**：`provider_keys` 模式；`si auth status` / `si auth login`（无凭据时 `session/new` 返回 `login_required`）
- **已验证能力**：`list_models`、`plan`、`session_permission_change`、`resume`（实测 `session/list` 与 `session/close` 可用，重启后能接着聊）；`fork`、`steer`、`compact`、`images`、`audio`、`file_attachments`、`questions`、`plan_review`、`session_goal`、`subtask_stop`、`orchestration_tools` 在完成端到端真实推理回合验证前保持 `false` / `[]`

## 安全与校验边界

- `runtime: "none"` 且 `interfaces: []`，零第三方 Python 代码进入 daemon 主进程，也不暴露 HTTP 接口。
- 通过 `contributions[0].manifest_sha256` 绑定 `agents/si/agent-manifest.json` 摘要，由 `plugin_runtime/acp_adapter_registration.py` 强校验加载；修改 `agent-manifest.json` 时必须同步更新该摘要。
- 包内仅随附 `zh-CN` 与 `en-US` 双语文案（`locales/zh-CN.json`、`locales/en-US.json`）；历史键名 `plugins.agent_si.*` 为宿主现行兼容契约，需与宿主联动调整。
