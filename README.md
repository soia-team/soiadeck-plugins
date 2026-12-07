# SoiaDeck 官方插件库 (`soia-team/soiadeck-plugins`)

本仓库为 **SoiaDeck 官方插件市场源码与索引仓库**，存放官方插件源码、市场清单（`registry.json`）、撤回清单（`revocations.json`）、发布者公钥登记表、JSON Schema 契约及确定性打包与校验工具。

> [!IMPORTANT]
> 当前分支 `chore/bootstrap-repo-structure` 为仓库纯骨架初始化阶段，仅包含目录规范、契约 Schema、校验/打包工具、CI 与公钥占位；首批官方插件将在 `main` 建立并开启分支保护后按**一插件一分支 + PR** 分阶段合入。

## 目录结构

```text
soia-team/soiadeck-plugins/
├── README.md                              # 本说明文档
├── LICENSE                                # MIT 许可协议
├── AGENTS.md                              # 仓级 AI 协作红线与质量门禁
├── registry.json                          # 官方市场索引（由 tools/generate_registry.py 派生）
├── revocations.json                       # 插件版本撤回清单
├── keys/
│   └── official-publishers.json           # 官方发布者 Ed25519 公钥与 26 位指纹（绝不含私钥）
├── schemas/
│   ├── plugin-manifest-v2.schema.json     # 与主仓对齐的 Manifest v2 契约镜像
│   ├── capability-descriptor.schema.json  # 能力描述符契约镜像
│   ├── official-publishers.schema.json    # 发布者公钥表契约
│   ├── registry.schema.json               # 市场索引契约
│   ├── revocations.schema.json            # 撤回清单契约
│   └── signed-inventory.schema.json       # 包内文件清单与摘要契约
├── plugins/                               # 官方插件源码目录（目录名 == plugin_id）
├── tools/                                 # 确定性打包、仓库门禁、索引生成与离线签发工具
└── .github/workflows/ci.yml               # PR / Push 自动门禁
```

## 预留官方插件 ID

经总控与 Owner 批复，首批 4 个官方插件 `plugin_id` 规划如下（具体实现将分别通过独立分支 + PR 接入）：

| `plugin_id` | 任务编号 | `runtime` | 定位说明 |
|---|---|---|---|
| `theme-pack-official` | `777.916` | `none` | 官方外观主题与壁纸包（纯预设与静态资源） |
| `otel-exporter` | `777.917` | `subprocess` | OpenTelemetry OTLP/HTTP 只读观测流水导出 |
| `webhook-notifier` | `777.918` | `subprocess` | 飞书 / 企业微信 / Telegram 脱敏通知外发 |
| `browser-host` | `T9.157` | `subprocess` | 作业台浏览器托管与人工接管（安全面单独审查） |

## 分发与离线签名规范

1. **Git 历史零二进制产物**：源码、`registry.json`、`revocations.json` 与公钥表进 Git；打包后的 `.zip` 与 `.sig` 一律挂 GitHub Releases，禁止提交进 Git 历史。
2. **私钥绝对离线**：
   - Ed25519 发布者密钥对仅由 Owner 在本机生成与持有私钥，严禁私钥进入仓库、CI 日志、测试夹具，也严禁由 AI Agent 生成或保管私钥。
   - 仓库内 `keys/official-publishers.json` 仅登记公钥与 26 字符指纹（发版前由 Owner 替换占位值）。
   - CI / 开发工具仅产出未签名包（`.zip`）与待签清单（`*.to-sign.json`）；正式发版签名由总控在 Owner 授权下通过 `tools/sign_release.py --sign` 读取仓外离线私钥完成。
3. **依赖边界**：
   - 所有插件 `backend/` 强制只使用 **Python 标准库**（禁任何第三方依赖，禁 `PyNaCl`）。
   - `tools/requirements-dev.txt` 中的 `PyNaCl` 与 `jsonschema` 仅用于本地校验/CI/离线签名脚本。

## 本地校验与打包

```bash
# 1. 运行全仓门禁（Schema、Manifest v2、AST 纯标准库、SVG 安全、无私钥/本地路径）
python3 tools/verify_repo.py

# 2. 检查派生索引一致性
python3 tools/generate_registry.py --check

# 3. 运行确定性打包与签名准备自测
python3 tools/build_package.py --self-test
python3 tools/sign_release.py --self-test

# 4. 打包单个插件（产出 dist/<plugin_id>-<version>.zip 与 .to-sign.json）
python3 tools/build_package.py --plugin plugins/<plugin_id> --output-dir dist
```

## 协作与合入流程

- 仓内所有变更必须通过独立功能分支提交 Pull Request，并经 CI 全绿后合入 `main`。
- `main` 分支建立后由 Owner 在 GitHub 启用分支保护；禁止任何自动化脚本或 AI Agent 直接修改仓库设置或直推 `main`。
