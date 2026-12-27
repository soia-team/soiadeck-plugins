# `ios-simulator` Plugin

Official SoiaDeck plugin providing macOS iOS Simulator hosting via `xcrun simctl`, live SSE screen streaming, screenshots and H.264 recordings, per-device session locking, a 0600 UDS MCP bridge with 11 Agent tools, and a fail-closed human-takeover barrier.

## Runtime & Security Model

- Pure Python standard library backend (`backend/`), zero third-party runtime dependencies.
- Local loopback HTTP/SSE ingress only (`ingress: "local"`), authenticated with `X-SoiaDeck-Plugin-Token` when `PLUGIN_PROXY_TOKEN` is set.
- Every subprocess invocation uses `shell=False` with all `SOIADECK_*` environment variables stripped.
- Single-device exclusivity: only one active session may hold a given simulator UDID at a time (`409 ios_simulator.device_busy`).
- Takeover barrier:
  - Human input and device actions return `409 ios_simulator.takeover_required` while `control_state` is `agent_active` or `awaiting_human`.
  - Agent MCP control, screenshot, and log tools are blocked while `control_state` is `awaiting_human` or `human_takeover`; only `ios_sim_status` and `ios_sim_request_human_takeover` remain allowed.
- Atomic 0600 process ledger (`owned-processes.json`) tracks active `recordVideo` processes and simulators booted by this plugin so exit cleanup only terminates/shuts down resources owned by this plugin.

## Settings

- `frame_fps` (`integer`, 1..10, default `2`): target SSE frame sampling rate.
- `idle_timeout_s` (`integer`, 30..3600, default `600`): idle timeout setting for managed sessions.

## MCP Tools

1. `ios_sim_list_devices`
2. `ios_sim_boot`
3. `ios_sim_shutdown`
4. `ios_sim_screenshot`
5. `ios_sim_tap`
6. `ios_sim_swipe`
7. `ios_sim_type`
8. `ios_sim_action`
9. `ios_sim_logs`
10. `ios_sim_status`
11. `ios_sim_request_human_takeover`
