# soiadeck-acp-si-agent

SoiaDeck 首个外部 A 档纯声明式 ACP 适配器插件样板（`si` / SoiaCode）。

- 启动方式：`si --mode acp`（stdio 换行分隔 JSON-RPC 2.0 ACP；不接受 `-C`，`cwd` 通过 `session/new` 传入）
- 隔离变量：`SOIACODE_HOME`（会话、配置、审计目录完全隔离，不读取宿主私密目录）
- 认证探测：`si auth status` / `si auth login`（`provider_keys` 模式，无凭据时 `session/new` 返回 `login_required`）
- 实测基线：`si 0.0.2-alpha.0.dev.20261228.3`（`protocolVersion: 1`），已验证 `list_models`、`plan`、`session_permission_change`、`session/list`、`session/close`；`resume`、`fork` 及需端到端真实推理回合验证的能力暂保持 `false` / `[]`
- 贡献类型：`acp_agent_adapter`（零第三方 Python 代码进入 daemon 主进程）
- 校验方式：通过 `manifest_sha256` 绑定 `agents/si/agent-manifest.json` 摘要，由 `plugin_runtime/acp_adapter_registration.py` 强校验加载。
