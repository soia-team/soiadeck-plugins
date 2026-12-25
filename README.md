# SoiaDeck 官方插件库 (`soia-team/soiadeck-plugins`)

本仓库是 **SoiaDeck 官方插件源码、市场索引与发布校验仓库**，承载已发布官方插件源码、市场索引（`registry.json`）、撤回清单（`revocations.json`）、发布者公钥登记表、Manifest v2 Schema 镜像以及确定性打包与离线签名工具。

## 目录结构

```text
soia-team/soiadeck-plugins/
├── README.md                              # 本说明文档
├── LICENSE                                # MIT 许可协议
├── AGENTS.md                              # 仓级 AI 协作红线、路由与必跑门禁
├── .agents/rules/                         # 双宿主项目规则导出副本（勿手改）
├── .claude/rules/                         # 双宿主项目规则导出副本（勿手改）
├── registry.json                          # 官方市场索引（由 tools/generate_registry.py 派生）
├── registry.json.sig                      # 官方市场索引 Ed25519 签名
├── revocations.json                       # 插件版本撤回清单
├── revocations.json.sig                   # 撤回清单 Ed25519 签名
├── keys/
│   └── official-publishers.json           # 官方发布者 Ed25519 公钥与 26 位指纹（绝不含私钥）
├── schemas/
│   ├── plugin-manifest-v2.schema.json     # 与 SoiaDeck 主仓字节对齐的 Manifest v2 契约镜像
│   ├── capability-descriptor.schema.json  # 能力描述符契约镜像
│   ├── official-publishers.schema.json    # 发布者公钥表契约
│   ├── registry.schema.json               # 市场索引契约
│   ├── revocations.schema.json            # 撤回清单契约
│   └── signed-inventory.schema.json       # 包内文件清单与摘要契约
├── plugins/                               # 官方插件源码目录（目录名 == manifest.plugin_id）
├── tools/                                 # 全仓校验、索引生成、确定性打包与离线签名工具
└── .github/workflows/ci.yml               # PR / Push 自动门禁
```

## 已上架官方插件

当前 `registry.json` 已登记并签发的 4 个官方插件：

| `plugin_id` | 最新版本 | `runtime` | 内存上限 | 定位说明 |
|---|---|---|---|---|
| `browser-host` | `0.1.3` | `subprocess` | 384 MiB | 作业台浏览器托管、动态视口与会话级本机预览豁免（安全类插件） |
| `otlp-exporter` | `0.1.0` | `subprocess` | 128 MiB | OpenTelemetry OTLP/HTTP 只读观测流水导出 |
| `theme-pack-official` | `0.1.0` | `none` | — | 官方外观主题与壁纸包（纯预设与静态资源） |
| `webhook-notify` | `0.1.0` | `subprocess` | 128 MiB | 飞书 / 企业微信 / Telegram 脱敏通知外发 |

## 规划迁入与可选扩展插件

按 SoiaDeck「核心壳与作业台轻量化、能力插件按需安装」路线，后续分阶段通过独立分支与 PR 迁入本仓：

| 顺序 | `plugin_id`（规划） | 来源与目标 |
|---|---|---|
| 1 | `local-network` | 已发布 v0.2.0；从 SoiaDeck 主仓迁出为首批外置官方插件，打通 GitHub 安装、动态挂载与升级回滚边界 |
| 2 | `local-llm` | 已发布 v0.1.0；复用 `local-network` 跑通的宿主插件契约，从主仓迁出以大幅瘦身主安装包 |
| 可选 | `soia-cleaner` | 外部 Agent 与开发工具空间清理可选插件（架构与安全边界审定后接入） |

## 工程红线与分发签名规范

1. **Git 历史零二进制产物**：源码、`registry.json`、`revocations.json` 与公钥表进 Git；打包后的 `.zip` 与 `.sig` 一律挂 GitHub Releases，禁止提交进 Git 历史。
2. **私钥绝对离线**：
   - 正式的 Ed25519 发布者密钥对由 Owner 离线生成与保管。Owner 换上自己的密钥之前，授权总控代为生成并离线保管一把临时密钥（`soia-official-2026-interim-ed25519`）。其他人和 CI 一律不得生成或接触发布者私钥。
   - 严禁私钥进入仓库、CI 日志、测试夹具或任何 AI 代理会话的对话内容。
   - `soia-official-2026-ed25519` 已撤销：它的私钥由谁持有无法确认，不得再改回 `active`。
   - `keys/official-publishers.json` 只存放公钥、Key ID、状态与 26 字符指纹。
   - 贡献者与 CI 只产出未签名包（`.zip`）与待签清单（`*.to-sign.json`）；正式发版签名由总控在 Owner 授权下通过 `tools/sign_release.py --sign-market` 离线签发，步骤见「签名与更换密钥」。
3. **插件后端纯标准库**：
   - `plugins/*/backend/` 严禁引入任何第三方 Python 依赖（禁止 `PyNaCl`、`requests`、`jsonschema` 等）。
   - `tools/requirements-dev.txt` 中的 `PyNaCl` 与 `jsonschema` 仅限 `tools/` 本地校验、CI 与离线签发脚本使用。
4. **安全与契约红线**：
   - 官方插件默认保持 `ingress: "local"`，不得开启 `remote_access: true`，内存声明 `<= 512 MiB`，不声明自定义 SQL 迁移钩子，子进程调用必须 `shell=False`，SVG 静态资源禁止脚本与内联事件。
   - `schemas/` 中的 Manifest v2 与能力描述符 Schema 须与 SoiaDeck 主仓保持逐字节一致。

## 本地校验与打包

提交 PR 前必须逐条独立运行以下命令，确保退出码均为 `0`：

```bash
# 1. 全仓门禁（Schema、Manifest v2、AST 纯标准库、SVG 安全、无私钥/本地路径）
python3 tools/verify_repo.py

# 2. 校验派生市场索引一致性
python3 tools/generate_registry.py --check

# 3. 确定性打包与签名准备自测
python3 tools/build_package.py --self-test
python3 tools/sign_release.py --self-test

# 4. 格式与空白检查
git diff --check

# 5. 打包单个插件（产出 gitignored 的 dist/<plugin_id>-<version>.zip 与 .to-sign.json）
# 带界面的插件先构建界面（需要装好依赖、停在 web/host-sdk.lock.json 所记提交的 SoiaDeck 检出）
python3 tools/build_web.py --plugin plugins/<plugin_id> --host-repo <SoiaDeck 检出>
python3 tools/build_package.py --plugin plugins/<plugin_id> --output-dir dist
```

带界面的插件发布时，把 `web/dist/build-info.json` 原样复制成 `web/released-build-info.json` 一起提交；构建产物不进仓库，检查靠它核对发布过的包。

## 签名与更换密钥

### 签一次

一条命令签完市场索引、撤回清单和索引里列出的每个包，并逐个验过。只能由持有私钥的人运行，私钥文件必须在仓库之外。

```bash
# 1. 取回线上已发布的包。只签原文件，不要重新打包
gh release list --repo soia-team/soiadeck-plugins --json tagName --jq '.[].tagName' \
  | xargs -I{} gh release download {} --repo soia-team/soiadeck-plugins --pattern '*.zip' --dir dist/release --skip-existing

# 2. 签名并验证，末行必须是 MARKET_SIGNATURES: OK
python3 tools/sign_release.py --sign-market --zip-dir dist/release --key-file <仓库外的私钥文件> --sig-dir dist/signatures

# 3. 只用公钥再验一遍（任何人都能跑）
python3 tools/sign_release.py --verify-market --zip-dir dist/release --sig-dir dist/signatures
```

私钥文件内容是 32 字节种子的 base64 或 64 位十六进制。遇到以下情况会直接拒签，不写出任何文件：私钥与公钥表里 `active` 的公钥对不上，包与索引的摘要或大小不符，索引里的 `key_id` 或签名文件名不对，输出目录不是空的。

### 上线顺序

1. 把 `dist/signatures/<包名>.zip.<key_id>.sig` 传到各自的 GitHub Release。文件名带 `key_id`，不覆盖旧签名。
2. 把 `registry.json.sig` 和 `revocations.json.sig` 复制到本仓根目录，提交到 PR，先不合入。
3. 把 `registry.json`、`registry.json.sig`、`revocations.json`、`keys/official-publishers.json` 同步到 SoiaDeck 主仓的 `platform/backend/soiadeck_platform/plugin_runtime/bundled_market/`，发布新版应用。
4. 新版应用发布后，再合入本仓 PR，市场随即切换。

先换市场的话，还没升级的应用刷新市场会失败。已安装的插件不受影响，不会停用，也不丢数据。

### 换成新的密钥

1. 在 `keys/official-publishers.json` 加一条新公钥，`status` 写 `active`；旧的改为 `revoked`，条目保留。
2. 把各插件 `release-metadata.json` 的 `key_id` 和 `signature_url` 结尾换成新的 `key_id`。
3. 运行 `python3 tools/generate_registry.py --write`。
4. 按「签一次」和「上线顺序」走完。

指纹是公钥 32 字节的 SHA-256 做 base32 后取前 26 位。应用不再相信旧密钥签过的本地缓存，会改用随包的撤回清单，所以第 3 步同步的 `revocations.json` 必须是最新的。

## 分支保护与协作流程

- **默认保护分支 `main`**：已启用分支保护（必须通过 Pull Request 合入、至少 1 人 Approve、推送新提交自动重置旧审批、禁止 `force-push`、禁止删分支）。
- **一插件一分支一 PR**：所有内部与外部协作者均从 `origin/main` 拉取功能分支（`feat/<plugin-id>-<slug>`、`fix/<plugin-id>-<slug>`、`docs/<slug>`），本地过完上述 5 道门禁且 CI 全绿后提交 PR，由总控审核合入。
- **安全类插件双审**：涉及网络、本机文件、浏览器托管或系统权限的插件（如 `browser-host`、`local-network`、`local-llm`、`soia-cleaner`）合入前须完成总控亲审与独立安全复核。
- **规则真源**：`.agents/rules/` 与 `.claude/rules/` 为规则仓自动导出副本，请勿手改；如需调整仓级规则，请通过规则仓真源更新并重新导出。
