# `soiadeck-acp-opencode-agent`

通过 ACP 清单与隔离 IPC Worker 接入 **OpenCode CLI** 的官方插件，支持可用性探测与协议事件规范化。

## 分类与市场元数据

| 字段 | 当前值（与 `soiadeck-plugin.json` 对齐） |
|---|---|
| `plugin_id` | `soiadeck-acp-opencode-agent` |
| `version` | `0.1.0` |
| `kind` | `product` |
| `category` | `agents` |
| `trust_tier` | `verified-market` |
| `runtime` | `none`（manifest 未启用常驻后端；包内另含隔离 `ipc_worker.py`） |
| `api_version` / `host_api` | `soiadeck.plugin/v2` / `>=0.18.0 <1.0.0` |
| `entrypoints` | `backend`: `""`；`web`: `""` |
| `storage.namespace` / `blob_classes` | `soiadeck-acp-opencode-agent` / `[]` |
| `display_name_key` | `plugins.agent_opencode.title` |
| `description_key` | `plugins.agent_opencode.description` |
| `display_name` | `zh-CN`：OpenCode ACP 适配器；`en-US`：OpenCode ACP Adapter |
| `summary` | `zh-CN`：通过 ACP 清单与隔离 IPC Worker 接入 OpenCode CLI，支持可用性探测与协议事件规范化。；`en-US`：ACP adapter with an isolated IPC worker for OpenCode CLI availability probing and event normalization. |
| `contributions` | `soiadeck-acp-opencode-agent.acp.opencode`（`acp_agent_adapter`，`resource_id`: `soiadeck-acp-opencode-agent.opencode`，`agent_id`: `opencode`） |
| 能力与接口声明 | `provides`: `[]`；`required_platform_capabilities`: `[]`；`interfaces`: `[]`；`settings_schema`: 空对象 |
| 发布状态 | 源码就绪（`release-metadata.json` 中 `versions: []`，待离线签发首版 Release 后进入 `registry.json`） |

## 前置条件、启动与认证

信息与 `agents/opencode/agent-manifest.json` 保持一致：

- **支持级别 / 接入方式**：`experimental` / `integrated_harness`（`driver`: `acp`，`channel`: `acp`）
- **最低版本 / 已验证版本**：`min_version`: `2.4.1`；`verified_versions`: `2.4.1`
- **安装方式**：推荐通过 npm 安装 `npm install -g opencode-ai`（亦支持 GitHub Releases：<https://github.com/anomalyco/opencode/releases>；官方升级命令 `opencode upgrade`；扫描目录含 `.opencode/bin`）
- **启动命令**：`opencode acp`（工作目录模式：`session_working_directory`）
- **认证模式 / 登录命令**：`provider_keys` / `opencode auth login`
- **已声明主要能力**：支持 `local_model_endpoint_override`、`subagents`、`compact`、`steer`、`usage: "context"`、`usage_context: "turn_end"`、`cost`、`list_models`、`stream_granularity: "message"`、`approvals: "native"`、`diffs: "agent_reported"`、`resume`、`images`、`session_permission_change`、`permission_modes_facade`（默认档 `opencode:build`，可选 `opencode:build` / `opencode:plan`）、`attachment_outside_workspace`、`session_delete`；`rewind`、`balance`、`plan`、`quota_probe`、`subscription_chip` 当前为 `false`

## IPC Worker 与安全边界

- 仓库内附带纯 Python 标准库 `ipc_worker.py`（`soiadeck.acp-tier-b-ipc/v1` 协议骨架），目前通过 stdin/stdout 单行 JSON-RPC 2.0 处理 `probe`（基于 `shutil.which("opencode")`）、`list_models`、`normalize_event` 与 `auth_status`。
- `soiadeck-plugin.json` 当前声明 `runtime: "none"` 且 `interfaces: []`，未暴露 HTTP 接口；后续待 B 档 `subprocess` 插件 IPC 正式接线后，再迁移对应宿主侧适配逻辑。
- 宿主通过 `contributions[0].manifest_sha256` 对 `agents/opencode/agent-manifest.json` 执行 SHA-256 校验后加载；修改 `agent-manifest.json` 时必须同步更新该摘要。
- 包内仅随附 `zh-CN` 与 `en-US` 双语文案（`locales/zh-CN.json`、`locales/en-US.json`）；历史键名 `plugins.agent_opencode.*` 为宿主现行兼容契约，需与宿主联动调整。
