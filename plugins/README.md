# 官方插件源码目录 (`plugins/`)

每个官方插件独占一个以精确 `plugin_id` 命名的子目录，推荐结构如下：

```text
plugins/<plugin_id>/
├── soiadeck-plugin.json   # Manifest v2（符合 schemas/plugin-manifest-v2.schema.json）
├── release-metadata.json  # 已发版版本与摘要索引（未上架首版时 versions 为空数组）
├── locales/
│   ├── zh-CN.json
│   └── en-US.json
├── assets/                # 可选：主题预设、静态图标或壁纸（禁脚本）
├── backend/               # 可选：runtime="subprocess" 时的纯 Python 标准库后端
│   └── main.py
├── web/                   # 可选：独立构建的 Web 贡献源码与 host-sdk.lock.json
├── tests/                 # 插件独立隔离自测（本地桩服务）
└── README.md
```

## 目录现状

当前共收录 **17 款**官方插件源码目录：

- **受控历史短 ID 白名单（4 款，均已上架 `registry.json`，`category: "tools"`，`runtime: "subprocess"`）**：
  - `browser-host`：受管浏览器引擎
  - `ios-simulator`：iOS 模拟器
  - `local-llm`：本机模型
  - `local-network`：本地网络监控
- **四段命名（13 款，均已上架 `registry.json`，均已配备 `README.md`）**：
  - `agents`（10 款）：`soiadeck-acp-copilot-agent`、`soiadeck-acp-cursor-agent`、`soiadeck-acp-gemini-agent`、`soiadeck-acp-grok-agent`、`soiadeck-acp-hermes-agent`、`soiadeck-acp-kimi-agent`、`soiadeck-acp-opencode-agent`、`soiadeck-acp-qoder-agent`、`soiadeck-acp-qwen-agent`（以上 `0.1.0`）、`soiadeck-acp-si-agent`（`0.1.2`）
  - `themes`（1 款）：`soiadeck-theme-official-pack`（`0.1.1`）
  - `notify`（1 款）：`soiadeck-notify-webhook-plugin`（`0.1.1`）
  - `tools`（1 款）：`soiadeck-ops-otlp-plugin`（`0.1.1`）

C 档 4 款插件的分类核验、双语/五语种差异与旧命名兼容层跨仓引用清理预备清单见 [`docs/c-tier-plugins-and-legacy-naming.md`](../docs/c-tier-plugins-and-legacy-naming.md)；13 款四段命名插件的只读一致性单测见 [`tests/test_four_segment_plugins_consistency.py`](../tests/test_four_segment_plugins_consistency.py)。
