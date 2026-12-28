# `soiadeck-acp-qwen-agent`

通过 ACP 清单与隔离 IPC Worker 接入 **Qwen Code CLI** 的官方插件，支持可用性探测与协议事件规范化。

## 分类与市场元数据

| 字段 | 当前值（与 `soiadeck-plugin.json` 对齐） |
|---|---|
| `plugin_id` | `soiadeck-acp-qwen-agent` |
| `version` | `0.1.0` |
| `kind` | `product` |
| `category` | `agents` |
| `trust_tier` | `verified-market` |
| `runtime` | `none`（manifest 未启用常驻后端；包内另含隔离 `ipc_worker.py`） |
| `api_version` / `host_api` | `soiadeck.plugin/v2` / `>=0.18.0 <1.0.0` |
| `entrypoints` | `backend`: `""`；`web`: `""` |
| `storage.namespace` / `blob_classes` | `soiadeck-acp-qwen-agent` / `[]` |
| `display_name_key` | `plugins.agent_qwen.title` |
| `description_key` | `plugins.agent_qwen.description` |
| `display_name` | `zh-CN`：Qwen Code ACP 适配器；`en-US`：Qwen Code ACP Adapter |
| `summary` | `zh-CN`：通过 ACP 清单与隔离 IPC Worker 接入 Qwen Code CLI，支持可用性探测与协议事件规范化。；`en-US`：ACP adapter with an isolated IPC worker for Qwen Code CLI availability probing and event normalization. |
| `contributions` | `soiadeck-acp-qwen-agent.acp.qwen`（`acp_agent_adapter`，`resource_id`: `soiadeck-acp-qwen-agent.qwen`，`agent_id`: `qwen`） |
| 能力与接口声明 | `provides`: `[]`；`required_platform_capabilities`: `[]`；`interfaces`: `[]`；`settings_schema`: 空对象 |
| 发布状态 | 源码就绪（`release-metadata.json` 中 `versions: []`，待离线签发首版 Release 后进入 `registry.json`） |

## 前置条件、启动与认证

信息与 `agents/qwen/agent-manifest.json` 保持一致：

- **支持级别 / 接入方式**：`experimental` / `subscription_cli`（`driver`: `acp`，`channel`: `acp`）
- **最低版本 / 已验证版本**：`min_version`: `0.24.4`；`verified_versions`: `0.24.4`
- **安装方式**：推荐通过 npm 安装 `npm install -g @qwen-code/qwen-code`（官方仓库：<https://github.com/QwenLM/qwen-code>）
- **启动命令**：`qwen --acp`（工作目录模式：`session_working_directory`）
- **认证模式 / 登录命令**：`interactive_only`（无独立 `login_argv`，需在终端交互完成认证）
- **已声明主要能力**：支持 `images`（单回合上限 `4` 张）、`plan`、`usage_context: "live"`、`approvals: "native"`、`diffs: "agent_reported"`、`resume`、`subagents`、`stream_granularity: "message"`、`list_models`、`session_permission_change`、`permission_modes_facade`（默认档 `qwen:auto`，可选 `qwen:plan` / `qwen:default` / `qwen:auto-edit` / `qwen:auto` / `qwen:yolo`）；`steer`、`compact`、`rewind`、`balance`、`cost`、`quota_probe`、`subscription_chip` 当前为 `false`

## IPC Worker 与安全边界

- 仓库内附带纯 Python 标准库 `ipc_worker.py`（`soiadeck.acp-tier-b-ipc/v1` 协议骨架），目前通过 stdin/stdout 单行 JSON-RPC 2.0 处理 `probe`（基于 `shutil.which("qwen")`）、`list_models`、`normalize_event` 与 `auth_status`。
- `soiadeck-plugin.json` 当前声明 `runtime: "none"` 且 `interfaces: []`，未暴露 HTTP 接口；后续待 B 档 `subprocess` 插件 IPC 正式接线后，再迁移对应宿主侧适配逻辑。
- 宿主通过 `contributions[0].manifest_sha256` 对 `agents/qwen/agent-manifest.json` 执行 SHA-256 校验后加载；修改 `agent-manifest.json` 时必须同步更新该摘要。
- 包内仅随附 `zh-CN` 与 `en-US` 双语文案（`locales/zh-CN.json`、`locales/en-US.json`）；历史键名 `plugins.agent_qwen.*` 为宿主现行兼容契约，需与宿主联动调整。
