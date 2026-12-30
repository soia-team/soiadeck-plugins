# `ios-simulator` Plugin

Official SoiaDeck plugin providing macOS iOS Simulator hosting via `xcrun simctl`, live SSE screen streaming, screenshots and H.264 recordings, per-device session locking, a 0600 UDS MCP bridge with 11 Agent tools, and a fail-closed human-takeover barrier.

## Classification & Market Metadata

| Field | Current Value (`soiadeck-plugin.json`) |
|---|---|
| `plugin_id` | `ios-simulator` (legacy short-ID allowlist `LEGACY_PLUGIN_ID_ALLOWLIST`) |
| `category` | `tools` |
| `version` (source / latest released) | `0.1.3` / `0.1.2` |
| `trust_tier` / `runtime` / `memory_limit_mb` | `verified-market` / `subprocess` / `384` |
| `host_api` / `api_version` / `web_protocol` | `>=0.20.0 <1.0.0` / `soiadeck.plugin/v2` / `1` |
| `entrypoints` | `backend`: `backend/main.py`; `web`: `web/dist/index.js` |
| `storage.namespace` / `blob_classes` | `ios-simulator` / `captures`, `recordings` |
| `display_name_key` | `plugins.ios_simulator.title` |
| `description_key` | `plugins.ios_simulator.description` |
| `display_name` | `zh-CN`: iOS 模拟器; `en-US`: iOS Simulator |
| `summary` | `zh-CN`: 基于 xcrun simctl 的 iOS 模拟器作业台面板，支持实时画面流、截图录屏、MCP 与人工接管。; `en-US`: macOS xcrun simctl workspace panel with live frames, captures, MCP tools, and human takeover. |
| Declarations | 13 local HTTP interfaces (7 `GET` / 6 `POST`), 4 `provides`, 1 `required_platform_capabilities`, 3 `contributions`, 1 notification type (`ios-simulator.takeover-required`) |
| Naming & locale notes | Retains the legacy short ID while coupled to host `IOS_SIMULATOR_PLUGIN_ID` and published releases; package bundles `zh-CN` / `en-US` only, and host 5-locale / wording gaps are tracked in [`docs/c-tier-plugins-and-legacy-naming.md`](../../docs/c-tier-plugins-and-legacy-naming.md). |

## Runtime & Security Model

- Pure Python standard library backend (`backend/`), zero third-party runtime dependencies.
- Local loopback HTTP/SSE ingress only (`ingress: "local"`), authenticated with `X-SoiaDeck-Proxy-Token` when `PLUGIN_PROXY_TOKEN` is set.
- Every subprocess invocation uses `shell=False` with all `SOIADECK_*` environment variables stripped.
- Single-device exclusivity: only one active session may hold a given simulator UDID at a time (`409 ios_simulator.device_busy`).
- Takeover barrier:
  - Human input and device actions return `409 ios_simulator.takeover_required` while `control_state` is `agent_active` or `awaiting_human`.
  - Agent MCP control, screenshot, and log tools are blocked while `control_state` is `awaiting_human` or `human_takeover`; only `ios_sim_status` and `ios_sim_request_human_takeover` remain allowed.
  - Notification lifecycle: `ios-simulator.takeover-required` is emitted only when the Agent enters `awaiting_human` via `ios_sim_request_human_takeover`; manual HTTP `takeover` transitions directly to `human_takeover` without emitting that notification.
- Atomic 0600 process ledger (`owned-processes.json`) tracks active `recordVideo` processes and simulators booted by this plugin so exit cleanup only terminates/shuts down resources owned by this plugin.

## Host & Sandbox Panel Boundaries

- **Manifest `workspace_panel` declaration**: `schemas/plugin-manifest-v2.schema.json` is mirrored byte-for-byte from the SoiaDeck main repository and defines `workspace_panel_contribution` with a strict 7-field read-only `payload` allowlist (`panel_id`, `icon`, `shortcut`, `label`, `label_key`, `hint`, `platforms`, `additionalProperties: false`). `ios-simulator.panel` declares `panel_id: "ios-simulator.panel"`, `icon: "phone"`, `shortcut: "I"`, `label_key: "plugins.ios_simulator.title"`, and `platforms: ["darwin"]`.
- **Sandbox exports & channel contract**: `web/src/index.ts` exports `WorkspacePanel` (reading `props.view.sub` with `props.view.arg` fallback) to match `WorkspacePanelFrame`'s `componentExport: "WorkspacePanel"`, while keeping `PluginIosSimulatorPanel` as a backward-compatible alias. Wildcard `window.parent.postMessage(..., "*")` broadcasts and legacy `CustomEvent` window dispatches are removed; panel events (`t: "open-session"` / `t: "composer.attach"`) go strictly through explicit callbacks or the validated `PluginFrame` private `MessageChannel` sender (`setPanelBridgeSender` / `createPanelComposerAttachMessage`).
- **Native host view vs fallback web panel**: In the main desktop app, `AuxIosSimPane` renders the native workbench surface using the host UI system. This repository's `web/` package is a standalone sandbox fallback panel built via `tools/build_web.py --host-repo <soiadeck>` (no standalone `@soiadeck/ui-system-ts` install exists in this repo). UI controls keep StyleX token imports from `@soiadeck/ui-system-ts/tokens.stylex`, `SimIcons.tsx` holds shared `currentColor` `<svg>` glyphs with zero inline handlers/scripts, and `SimAnnotationOverlay.tsx` uses `<svg>` only for live vector annotation overlays.
- **English wording consistency**: `web/src/i18n/messages.en-US.json` uses `"Agent active"` for `ios-simulator.ctl.agent` to match host terminology across all 5 web locale files (`zh-CN`, `en-US`, `ja-JP`, `zh-TW`, `de-DE`).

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
