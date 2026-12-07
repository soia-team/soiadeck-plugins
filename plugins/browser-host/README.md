# browser-host

SoiaDeck 官方作业台受管浏览器插件核心（`runtime: "subprocess"`）。

## 引擎核安全与边界

1. **纯 Python 标准库实现**：`backend/` 仅使用 Python 标准库，无第三方依赖。
2. **仅使用 `--remote-debugging-pipe`**：通过匿名管道映射 FD 3/4 进行 NUL 分隔 CDP 通信，严禁开启任何 TCP 调试端口；不支持即返回 `browser.runtime_incompatible`，不静默回退端口。
3. **只读浏览器探测与降级**：仅只读扫描本机已安装 Chromium 系浏览器及用户显式配置路径，找不到时降级为 `browser.runtime_not_found`，不自动下载外部浏览器，不读取用户默认浏览器 Profile。
4. **纵深禁访与防 DNS 重绑定**：校验协议、IPv4/IPv6 全保留与内网地址、IPv4 映射地址（`::ffff:0:0/96`）、SoiaDeck 保护端口、3xx 重定向逐跳及建连后 `remoteIPAddress` 复核；覆盖 `Fetch`/`XHR`/`WebSocket`/`EventSource`/`ServiceWorker` 及非 GET 请求；默认启用 `--no-proxy-server`，WebRTC 强制禁用非代理 UDP（`disable_non_proxied_udp`）。
5. **证书、下载、上传与剪贴板隔离**：不跳过证书错误；Agent 态禁止可执行文件下载与文件上传，剪贴板权限默认拒绝；子进程剥离所有 `SOIADECK_*` 环境变量。
