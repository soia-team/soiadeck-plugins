"""Unified subprocess runtime entrypoint for P1-2 engine, P1-3 MCP takeover, and P1-4 HTTP/SSE."""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import stat
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "backend"

from .browser_engine import (
    BrowserEngine,
    DEFAULT_IDLE_TIMEOUT_S,
    DEFAULT_SESSION_IDLE_TIMEOUT_S,
)
from .browser_host_p1_4.p1_4_http import (
    BrowserHostP14Runtime,
    _P14RequestHandler,
    write_port_file_atomic,
)
from .engine_adapters import BrowserEngineCdpTransport, EngineBrowserPageAdapter
from .errors import BrowserEngineError
from .mcp_errors import BrowserToolError
from .p1_3_service import P13BrowserService
from .takeover_notifications import DaemonHttpNotificationSink

_PARENT_WATCH_INTERVAL_S = 0.5
_SHUTDOWN_HARD_EXIT_S = 7.0


class _UnifiedServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        runtime: BrowserHostP14Runtime | None,
    ) -> None:
        self.runtime = runtime
        super().__init__(server_address, handler_cls)


def _parse_protected_ports_env(raw: str | None) -> list[int]:
    if not raw:
        return []
    out: list[int] = []
    for part in str(raw).split(","):
        cleaned = part.strip()
        if cleaned.isdigit():
            val = int(cleaned)
            if 1 <= val <= 65535:
                out.append(val)
    return out


def _load_startup_settings(config_dir: Path) -> dict[str, Any]:
    """Read host-managed 0600 settings.json safely if present."""
    settings_path = config_dir / "settings.json"
    if not settings_path.exists():
        return {}
    try:
        st = os.lstat(settings_path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            return {}
        loaded = json.loads(settings_path.read_text(encoding="utf-8"))
        return dict(loaded) if isinstance(loaded, dict) else {}
    except (OSError, UnicodeDecodeError, ValueError):
        return {}


def _is_posix() -> bool:
    return os.name != "nt"


def _resolve_mcp_socket_target(runtime_dir: Path) -> tuple[Path, Path | None]:
    """Resolve 0600 MCP socket path within sun_path limit without creating world-writable paths."""
    is_posix = _is_posix()
    override = os.environ.get("SOIADECK_BROWSER_MCP_SOCKET", "").strip()
    if override:
        target = Path(override)
        if not target.parent.exists():
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        return target, None
    runtime_dir.mkdir(parents=True, exist_ok=True)
    if is_posix:
        os.chmod(runtime_dir, 0o700)
    candidate = runtime_dir / "mcp.sock"
    if len(str(candidate).encode("utf-8")) <= 95:
        return candidate, None
    fallback_dir = Path(tempfile.mkdtemp(prefix="sdm-bh-"))
    if is_posix:
        os.chmod(fallback_dir, 0o700)
    return fallback_dir / "mcp.sock", fallback_dir


def _write_socket_pointer_atomic(pointer_file: Path, socket_path: str) -> None:
    pointer_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = pointer_file.with_name(f".{pointer_file.name}.{os.getpid()}.tmp")
    payload = socket_path.encode("utf-8") + b"\n"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        view = memoryview(payload)
        sent = 0
        while sent < len(payload):
            sent += os.write(fd, view[sent:])
    finally:
        os.close(fd)
    os.replace(tmp, pointer_file)


def _parse_positive_pid(raw: str | None) -> int | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned.isdigit():
        return None
    val = int(cleaned)
    return val if val > 1 else None


def _pid_is_dead(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    except OSError:
        return False
    return False


def _start_parent_watcher(
    stop_event: threading.Event,
    on_parent_gone: Any,
    *,
    expected_parent_pid: int | None = None,
    interval_s: float = _PARENT_WATCH_INTERVAL_S,
) -> threading.Thread:
    """Exit when the parent process that spawned this plugin is no longer alive."""
    initial_ppid = os.getppid()
    watch_pid = expected_parent_pid if expected_parent_pid is not None else initial_ppid

    def _watch() -> None:
        while not stop_event.is_set():
            current_ppid = os.getppid()
            parent_lost = (
                initial_ppid <= 1
                or current_ppid != initial_ppid
                or (watch_pid > 1 and _pid_is_dead(watch_pid))
            )
            if parent_lost:
                on_parent_gone("parent_gone")
                return
            stop_event.wait(interval_s)

    thread = threading.Thread(target=_watch, name="browser-host-parent-watch", daemon=True)
    thread.start()
    return thread


def _start_idle_reaper(
    stop_event: threading.Event,
    engine: BrowserEngine,
    is_viewer_or_takeover_busy: Any,
    *,
    idle_timeout_s: float,
) -> threading.Thread:
    """Reap Chromium after idle_timeout_s without tabs or session_idle_timeout_s with abandoned tabs."""
    poll_s = min(5.0, max(0.05, idle_timeout_s / 4.0))

    def _reap() -> None:
        while not stop_event.wait(poll_s):
            try:
                engine.reap_if_idle(viewer_or_takeover_busy=is_viewer_or_takeover_busy)
            except Exception:  # noqa: BLE001 - idle reaping must never crash the daemon loop
                pass

    thread = threading.Thread(target=_reap, name="browser-host-idle-reaper", daemon=True)
    thread.start()
    return thread


def _sync_active_tab_to_p14(
    engine: BrowserEngine,
    transport: Any,
    p1_4: BrowserHostP14Runtime,
    session_id: str,
) -> bool:
    """Copy the active tab URL, title, and history flags into P1-4 state and emit SSE."""
    tab = engine.active_tab_for_session(session_id)
    if tab is None:
        return False
    state = p1_4.registry.get_or_create(session_id)
    state.cdp_session_id = tab.cdp_session_id
    history_summary = getattr(transport, "_history_summary", None)
    if callable(history_summary):
        cur_url, title, can_back, can_forward = history_summary(tab)
        state.url = cur_url
        state.title = title
        state.can_go_back = can_back
        state.can_go_forward = can_forward
    else:
        cur_url = getattr(tab, "current_url", "")
        if isinstance(cur_url, str) and cur_url:
            state.url = cur_url
    state.updated_at = int(time.time())
    p1_4.relay.publish_state(session_id, state.to_state_event())
    return True


def _make_handler(
    service: P13BrowserService | None,
    engine: BrowserEngine | None = None,
    p1_4: BrowserHostP14Runtime | None = None,
    *,
    cdp_transport: Any | None = None,
) -> type[BaseHTTPRequestHandler]:
    class _Handler(_P14RequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        @property
        def _runtime(self) -> BrowserHostP14Runtime:  # type: ignore[override]
            if p1_4 is not None:
                return p1_4
            return getattr(self.server, "runtime")

        def _health_payload(self) -> dict[str, Any]:
            if engine is not None:
                payload = dict(engine.health_status())
                if service is not None:
                    p1_3_status = dict(service.health_status())
                    p1_3_status["mcp_uds_ready"] = True
                    payload["p1_3"] = p1_3_status
                if p1_4 is not None:
                    payload["p1_4"] = {"module": "p1_4", "ok": True}
                return payload
            if service is not None:
                return service.health_status()
            return {"state": "ready"}

        def do_GET(self) -> None:  # noqa: N802
            if p1_4 is not None and not self._authorized():
                self._send_json(403, {"code": "auth.proxy_token_invalid", "error": {"code": "auth.proxy_token_invalid", "message": "Invalid proxy token"}})
                return
            path = urlsplit(self.path).path
            if path in ("/health", "/_internal/health", "/api/plugins/browser-host/health"):
                self._send_json(200, self._health_payload())
                return
            if path == "/api/plugins/browser-host/runtime-status":
                status = self._health_payload()
                code = 200 if status.get("state") != "degraded" else 503
                self._send_json(code, status)
                return
            if p1_4 is not None:
                if engine is not None:
                    engine.touch_activity()
                super().do_GET()
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

        def do_POST(self) -> None:  # noqa: N802
            if p1_4 is not None and not self._authorized():
                self._send_json(403, {"code": "auth.proxy_token_invalid", "error": {"code": "auth.proxy_token_invalid", "message": "Invalid proxy token"}})
                return
            parsed = urlsplit(self.path)
            path = parsed.path
            if engine is not None and path != "/_internal/config":
                engine.touch_activity()
            prefix = "/api/plugins/browser-host/sessions/"
            suffix = "/control"
            is_session_control = path.startswith(prefix) and path.endswith(suffix)
            is_flat_control = path == "/api/plugins/browser-host/control"
            if service is not None and (is_session_control or is_flat_control):
                ok, body = self._read_json_body()
                if not ok:
                    return
                if is_session_control:
                    session_id = unquote(path[len(prefix) : -len(suffix)]).strip("/")
                else:
                    query = parse_qs(parsed.query)
                    session_id = (
                        (query.get("session_id") or [None])[0]
                        or (body.get("session_id") if isinstance(body.get("session_id"), str) else None)
                        or ""
                    ).strip()
                if not session_id:
                    self._send_json(400, {"error": {"code": "validation.invalid_input", "message": "Invalid control request"}})
                    return
                try:
                    action = str(body.get("action", ""))
                    note = body.get("note") if isinstance(body.get("note"), str) else None
                    page_id = body.get("page_id") if isinstance(body.get("page_id"), str) else None
                    ref = body.get("ref") if isinstance(body.get("ref"), str) else None
                    state = service.control(session_id, action=action, note=note, page_id=page_id, ref=ref)
                    if p1_4 is not None:
                        p1_4.registry.get_or_create(session_id)
                        if action == "approve_submit":
                            st = p1_4.registry.get_or_create(session_id)
                            st.mode = str(state.get("state") or st.mode)
                            st.wait_reason = None
                            st.updated_at = int(time.time())
                            p1_4.relay.publish_state(session_id, st.to_state_event())
                        else:
                            p1_4.input_service.handle_control(session_id, body)
                            if action == "handback" and engine is not None:
                                _sync_active_tab_to_p14(
                                    engine,
                                    cdp_transport if cdp_transport is not None else p1_4.transport,
                                    p1_4,
                                    session_id,
                                )
                    self._send_json(200, state)
                except BrowserToolError as exc:
                    self._send_json(400, exc.to_error_object())
                return
            if p1_4 is not None:
                super().do_POST()
                return
            self._send_json(404, {"error": {"code": "resource.not_found", "message": "Not found"}})

    return _Handler


def main(argv: list[str] | None = None) -> int:
    """Run local loopback control server managing P1-2 engine, P1-3 MCP takeover, and P1-4 SSE/input."""
    parser = argparse.ArgumentParser(description="SoiaDeck browser-host subprocess runtime")
    parser.add_argument("--data-dir", default=os.environ.get("PLUGIN_DATA_DIR", "."))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PLUGIN_BIND_PORT", "0")))
    parser.add_argument("--browser-path", default="", help="Optional configured Chromium executable path")
    parser.add_argument("--proxy-mode", default=None, choices=("direct", "system"))
    parser.add_argument("--notification-url", default="")
    parser.add_argument("--idle-timeout-s", type=float, default=DEFAULT_IDLE_TIMEOUT_S)
    parser.add_argument("--session-idle-timeout-s", type=float, default=DEFAULT_SESSION_IDLE_TIMEOUT_S)
    parser.add_argument("--shutdown-hard-exit-s", type=float, default=_SHUTDOWN_HARD_EXIT_S)
    args = parser.parse_args(argv)

    data_root = Path(args.data_dir).resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    config_dir = Path(os.environ.get("PLUGIN_CONFIG_DIR") or (data_root / "config")).resolve()
    runtime_dir = Path(os.environ.get("PLUGIN_RUNTIME_DIR") or (data_root / "runtime")).resolve()
    startup_settings = _load_startup_settings(config_dir)

    configured_exec = (
        args.browser_path.strip()
        or str(startup_settings.get("browser_executable_path") or "").strip()
        or None
    )
    proxy_mode = (
        args.proxy_mode
        or (str(startup_settings.get("proxy_mode") or "").strip() if startup_settings.get("proxy_mode") in ("direct", "system") else None)
        or "direct"
    )

    host = os.environ.get("PLUGIN_BIND_HOST", "127.0.0.1")
    port_file_env = os.environ.get("PLUGIN_PORT_FILE", "").strip()
    port_file = Path(port_file_env) if port_file_env else None
    proxy_token = os.environ.get("PLUGIN_PROXY_TOKEN", "")

    engine = BrowserEngine(
        data_root=data_root,
        configured_executable=configured_exec,
        proxy_mode=proxy_mode,
        protected_ports=tuple(_parse_protected_ports_env(os.environ.get("PLUGIN_PROTECTED_PORTS"))),
        idle_timeout_s=args.idle_timeout_s,
        session_idle_timeout_s=args.session_idle_timeout_s,
    )
    if args.port > 0:
        engine.add_protected_ports([int(args.port)])
    # Clean up verified stale Chromium processes from an earlier crash, but defer browser launch until first real use.
    engine.cleanup_stale_processes()
    engine.reconcile_downloads()

    cdp_transport = BrowserEngineCdpTransport(engine)
    sink = DaemonHttpNotificationSink.from_env(base_url=args.notification_url, fail_open=True)
    mcp_socket_target, fallback_sock_dir = _resolve_mcp_socket_target(runtime_dir)
    mcp_bridge_token = os.environ.get("SOIADECK_BROWSER_MCP_BRIDGE_TOKEN", "").strip()

    def _ensure_session_tab(session_id: str, state: Any) -> None:
        tab = cdp_transport.ensure_session_tab(
            session_id,
            width=max(320, int(getattr(state, "viewport_width", 1280))),
            height=max(240, int(getattr(state, "viewport_height", 800))),
        )
        state.cdp_session_id = tab.cdp_session_id
        if state.url == "about:blank" and tab.current_url:
            state.url = tab.current_url

    def _apply_internal_config(body: dict[str, Any]) -> dict[str, Any]:
        settings = body.get("settings")
        if not isinstance(settings, dict):
            return {"ok": True, "applied": {}}
        raw_protected = settings.get("protected_ports")
        if isinstance(raw_protected, list):
            valid_ports = [
                int(p)
                for p in raw_protected
                if isinstance(p, int) and not isinstance(p, bool) and 1 <= int(p) <= 65535
            ]
            if valid_ports:
                engine.add_protected_ports(valid_ports)
        exec_val = settings.get("browser_executable_path")
        configured = str(exec_val) if isinstance(exec_val, str) else None
        mode_val = settings.get("proxy_mode")
        mode = str(mode_val) if mode_val in ("direct", "system") else None
        applied = engine.apply_runtime_config(configured_executable=configured, proxy_mode=mode)
        return {"ok": True, "applied": applied}

    def _handle_localhost_exemption(
        *,
        session_id: str,
        action: str,
        url: str | None = None,
        host: str | None = None,
        port: int | None = None,
        protected_ports: tuple[int, ...] = (),
    ) -> dict[str, Any]:
        if protected_ports:
            engine.add_protected_ports(protected_ports)
        if action == "grant":
            chost, cport, origin = engine.grant_localhost_exemption(
                session_id,
                url=url,
                host=host,
                port=port,
                extra_protected_ports=protected_ports,
            )
            return {
                "ok": True,
                "action": "grant",
                "session_id": session_id,
                "host": chost,
                "port": cport,
                "origin": origin,
            }
        if url is None and host is None and port is None:
            count = engine.revoke_session_exemptions(session_id)
            return {"ok": True, "action": "revoke", "session_id": session_id, "revoked_count": count}
        removed = engine.revoke_localhost_exemption(session_id, url=url, host=host, port=port)
        return {"ok": True, "action": "revoke", "session_id": session_id, "revoked": removed}

    p1_4 = BrowserHostP14Runtime(
        cdp_transport,
        data_dir=data_root,
        proxy_token=proxy_token,
        navigate_handler=lambda sid, act, url, w, h: cdp_transport.navigate_session(
            sid, action=act, url=url, width=w, height=h
        ),
        session_tab_ensurer=_ensure_session_tab,
        config_handler=_apply_internal_config,
        exemption_handler=_handle_localhost_exemption,
        security_policy=engine.policy,
    )

    def _session_viewport_lookup(session_id: str) -> tuple[int, int]:
        st = p1_4.registry.get(session_id)
        if st is None:
            return 1280, 800
        return int(st.viewport_width), int(st.viewport_height)

    page_adapter = EngineBrowserPageAdapter(
        engine,
        transport=cdp_transport,
        viewport_lookup=_session_viewport_lookup,
    )

    def _sync_p14_from_mcp(session_id: str, snapshot: dict[str, Any]) -> None:
        engine.touch_activity()
        state = p1_4.registry.get_or_create(session_id)
        mode_val = snapshot.get("state")
        if isinstance(mode_val, str) and mode_val in ("idle", "agent_active", "awaiting_human", "human_takeover"):
            state.mode = mode_val
            state.wait_reason = (
                str(snapshot.get("reason") or "agent_request")
                if mode_val == "awaiting_human"
                else None
            )
        tab = engine.active_tab_for_session(session_id)
        if tab is not None:
            state.cdp_session_id = tab.cdp_session_id
            cur_url, title, can_back, can_forward = cdp_transport._history_summary(tab)
            state.url = cur_url
            state.title = title
            state.can_go_back = can_back
            state.can_go_forward = can_forward
        else:
            state.cdp_session_id = None
            state.url = str(snapshot.get("url") or "about:blank")
            state.title = str(snapshot.get("title") or "")
            state.can_go_back = False
            state.can_go_forward = False
        state.updated_at = int(time.time())
        p1_4.relay.publish_state(session_id, state.to_state_event())

    service = P13BrowserService(
        engine=page_adapter,
        notification_sink=sink,
        socket_path=mcp_socket_target,
        bridge_token=mcp_bridge_token,
        on_session_state_change=_sync_p14_from_mcp,
        profiles_root=p1_4.profiles_root,
    )
    mcp_socket_path = service.start_uds()
    os.environ["SOIADECK_BROWSER_MCP_SOCKET"] = mcp_socket_path
    socket_pointer_file = runtime_dir / "mcp.socket-path"
    _write_socket_pointer_atomic(socket_pointer_file, mcp_socket_path)
    server = _UnifiedServer(
        (host, int(args.port)),
        _make_handler(service, engine, p1_4, cdp_transport=cdp_transport),
        p1_4,
    )
    port = int(server.server_address[1])
    engine.add_protected_ports([port])
    if port_file is not None:
        write_port_file_atomic(port_file, port)
    print(
        json.dumps(
            {
                "event": "ready",
                "port": port,
                "mcp_socket": mcp_socket_path,
                "mcp_transport": service.uds_server.transport_mode,
                "health": engine.health_status(),
            }
        ),
        flush=True,
    )

    stop_event = threading.Event()
    shutdown_lock = threading.Lock()
    shutdown_started = False

    def _is_viewer_or_takeover_busy() -> bool:
        if service.takeover.has_active_or_takeover_sessions():
            return True
        if p1_4.relay.has_subscribers():
            return True
        return any(
            st.mode in ("awaiting_human", "human_takeover")
            for st in p1_4.registry.all_sessions()
        )

    def _request_shutdown(_reason: str) -> None:
        nonlocal shutdown_started
        with shutdown_lock:
            if shutdown_started:
                return
            shutdown_started = True
        stop_event.set()
        p1_4.shutdown_event.set()

        def _hard_deadline() -> None:
            time.sleep(max(0.1, float(args.shutdown_hard_exit_s)))
            # Never acquire engine locks here: if graceful stop is wedged on a lock, kill the browser group directly.
            engine.force_kill_browser_group_nowait()
            os._exit(0)

        threading.Thread(target=_hard_deadline, name="browser-host-shutdown-deadline", daemon=True).start()

        def _graceful() -> None:
            try:
                engine.stop()
            except Exception:  # noqa: BLE001 - continue shutting down HTTP server
                pass
            server.shutdown()

        threading.Thread(target=_graceful, name="browser-host-shutdown", daemon=True).start()

    def _handle_signal(_signum: int, _frame: Any) -> None:
        _request_shutdown("signal")

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    _start_parent_watcher(
        stop_event,
        _request_shutdown,
        expected_parent_pid=_parse_positive_pid(os.environ.get("PLUGIN_PARENT_PID")),
    )
    _start_idle_reaper(
        stop_event,
        engine,
        _is_viewer_or_takeover_busy,
        idle_timeout_s=args.idle_timeout_s,
    )
    try:
        server.serve_forever()
    finally:
        stop_event.set()
        p1_4.shutdown_event.set()
        server.server_close()
        p1_4.close()
        service.stop()
        engine.stop()
        try:
            socket_pointer_file.unlink(missing_ok=True)
        except OSError:
            pass
        if fallback_sock_dir is not None and fallback_sock_dir.exists():
            try:
                fallback_sock_dir.rmdir()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
