# browser-host

SoiaDeck 官方作业台受管浏览器插件核心（`runtime: "subprocess"`）。

## 引擎核安全与边界

1. **纯 Python 标准库实现**：`backend/` 仅使用 Python 标准库，无第三方依赖。
2. **仅使用 `--remote-debugging-pipe`**：通过匿名管道映射 FD 3/4 进行 NUL 分隔 CDP 通信，严禁开启任何 TCP 调试端口；不支持即返回 `browser.runtime_incompatible`，不静默回退端口。
3. **只读浏览器探测与降级**：仅只读扫描本机已安装 Chromium 系浏览器及用户显式配置路径，找不到时降级为 `browser.runtime_not_found`，不自动下载外部浏览器，不读取用户默认浏览器 Profile。
4. **纵深禁访与防 DNS 重绑定（IP pinning + WebSocket 代理兜底）**：插件进程内置仅监听 `127.0.0.1` 随机端口的本地过滤代理（强制每会话随机 `Proxy-Authorization` 凭据），支持 HTTP 与 HTTPS/WSS `CONNECT`（不解密）及 WebSocket `Upgrade`；代理内部仅执行一次 DNS 解析并校验全部 IP 与保护端口后直连已校验 IP（IP pinning，零二次解析），彻底消除 DNS 重绑定窗口与 WebSocket 握手后流量盲区。Chromium 启动禁用直连（移去 `--no-proxy-server`，强制 `--proxy-server=127.0.0.1:<port>` 与 `--proxy-bypass-list=<-loopback>`、`--disable-quic`、禁用 `AsyncDns`/`DnsOverHttps`/`PreconnectToSearch`/`NetworkPrediction` 及 `dns_prefetching`）与非代理 UDP（`disable_non_proxied_udp`）；CDP `Fetch` 作为第一道协议/方法/下载审计、`Network.responseReceived` 作为事后审计。
5. **证书、下载、上传与剪贴板隔离**：不跳过证书错误；Agent 态禁止可执行文件下载与文件上传，剪贴板权限默认拒绝；子进程剥离所有 `SOIADECK_*` 环境变量。
6. **动态视口自适应（v0.1.2+）**：提供 `POST /api/plugins/browser-host/sessions/{session_id}/viewport`，严格校验整型边界 `320..2560 × 240..1600`，通过 CDP `Emulation.setDeviceMetricsOverride` 幂等调整页面视口并主动推送匹配尺寸的最新 SSE `state` 与 `frame` 帧。
7. **本机开发服单端口窄豁免（v0.1.3+）**：提供 `POST /api/plugins/browser-host/sessions/{session_id}/localhost-exemptions`（`ingress: "local"`），严格按 `(session_id, 127.0.0.1|localhost|::1, exact_port)` 内存态授予/撤销单端口 `http://` 预览豁免；永久拒绝保护端口（含宿主动态 daemon 与活跃插件端口）、私有内网段、元数据、公网 302/子资源跳本机及非本机来源，退出或关闭会话自动回收。
8. **按需懒启动、空闲回收与无残留生命周期（v0.1.4+）**：插件启动时不再预拉起浏览器，首次实际用到再启动（未启浏览器时健康接口返回 `200 {"state":"idle"}`）；发现顺序改为独立浏览器引擎优先、`Google Chrome` 仅作最后兜底（显式配置路径仍最优先）；支持无页面空闲 2 分钟回收、遗留打开页面在无推流观看者且非人工接管时 30 分钟自动关页并回收（健康检查不计入活跃）；浏览器以独立进程组运行并登记 0600 原子台账，重启仅清理全部身份与孤儿条件（`ppid == 1`）匹配的历史残留；监听父进程退出（兼容透传 `PLUGIN_PARENT_PID` 及缺失该环境变量时回退 `os.getppid()`），退出时无锁 7 秒硬兜底强杀浏览器进程组并在 10 秒内结束。
9. **MCP 进阶调试工具与跨平台本地传输兼容（v0.1.5+）**：在原有 11 个工具基础上新增 `browser_console_messages`、`browser_network_requests`、`browser_select_page`、`browser_press_key`、`browser_evaluate`（共 16 个工具），全部纳入人工接管 fail-closed 互斥屏障与会话归属校验；控制台与网络采集均使用有界环形缓冲并严禁泄露 Cookie、`Authorization`、请求体及凭据；`browser_evaluate` 施加静态危险 API 拦截、超时（0.1–10s）、16KB 返回体积封顶与敏感信息脱敏。`mcp_token_uds.py` 在 macOS/Linux 保持 `AF_UNIX` + `0700` 目录 + `0600` socket 不变；在 Windows 下跳过 POSIX `os.chmod`，当 `AF_UNIX` 不可用或绑定失败时安全回退至 `127.0.0.1` 随机空闲端口 loopback 并强制校验 Bridge/Session Token（严禁监听 `0.0.0.0`）。
