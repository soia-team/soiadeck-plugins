# soiadeck-acp-si-agent

SoiaDeck 首个外部 A 档纯声明式 ACP 适配器插件样板（`si` / SoiaCode）。

- 启动方式：`si --mode acp`（stdio 换行分隔 JSON-RPC 2.0 ACP）
- 隔离变量：`SOIACODE_HOME`（会话、配置、审计目录完全隔离，不读取宿主私密目录）
- 贡献类型：`acp_agent_adapter`（零第三方 Python 代码进入 daemon 主进程）
- 校验方式：通过 `manifest_sha256` 绑定 `agents/si/agent-manifest.json` 摘要，由 `plugin_runtime/acp_adapter_registration.py` 强校验加载。
