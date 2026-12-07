# 官方插件源码目录 (`plugins/`)

每个官方插件独占一个以精确 `plugin_id` 命名的子目录，推荐结构如下：

```text
plugins/<plugin_id>/
├── soiadeck-plugin.json   # Manifest v2（符合 schemas/plugin-manifest-v2.schema.json）
├── locales/
│   ├── zh-CN.json
│   └── en-US.json
├── assets/                # 可选：主题预设、静态图标或壁纸（禁脚本）
├── backend/               # 可选：runtime="subprocess" 时的纯 Python 标准库后端
│   └── main.py
├── tests/                 # 插件独立隔离自测（本地桩服务）
└── README.md
```

## 骨架阶段说明

当前分支 `chore/bootstrap-repo-structure` **刻意不包含任何具体插件源码目录**；`main` 分支确立后，以下首批 4 个官方插件将按「一插件一分支 + PR」陆续接入：

- `theme-pack-official`（`G0.0.4.777.916`：官方外观主题与壁纸包，`runtime: "none"`）
- `otel-exporter`（`G0.0.4.777.917`：OpenTelemetry OTLP/HTTP 导出插件，`runtime: "subprocess"`）
- `webhook-notifier`（`G0.0.4.777.918`：飞书 / 企业微信 / Telegram 脱敏通知外发，`runtime: "subprocess"`）
- `browser-host`（`T9.157`：作业台浏览器托管与人工接管，`runtime: "subprocess"`，需总控安全亲审）
