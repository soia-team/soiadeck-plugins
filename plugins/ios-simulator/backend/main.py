"""Unified subprocess runtime entrypoint for the ios-simulator plugin."""

from __future__ import annotations

import argparse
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

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "backend"

from .http_server import (
    IosSimHttpRuntime,
    IosSimRequestHandler,
    IosSimThreadingHTTPServer,
    write_port_file_atomic,
)
from .mcp_token_uds import InMemoryTokenStore, IosSimUdsServer
from .mcp_tools import IosSimMcpDispatcher
from .process_ledger import SimulatorProcessLedger
from .session_manager import (
    DEFAULT_FRAME_FPS,
    DEFAULT_IDLE_TIMEOUT_S,
    SimulatorSessionManager,
)
from .simctl_driver import MacosSimulatorInputDriver, XcrunSimctlBackend
from .takeover_notifications import DaemonHttpNotificationSink, TakeoverNotificationBridge
from .takeover_state import TakeoverStateMachine

_PARENT_WATCH_INTERVAL_S = 0.5
_SHUTDOWN_HARD_EXIT_S = 15.0


def _load_startup_settings(config_dir: Path) -> dict[str, Any]:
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


def _resolve_mcp_socket_target(runtime_dir: Path) -> tuple[Path, Path | None]:
    override = os.environ.get("SOIADECK_IOS_SIM_MCP_SOCKET", "").strip()
    if override:
        target = Path(override)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        return target, None
    runtime_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(runtime_dir, 0o700)
    candidate = runtime_dir / "mcp.sock"
    if len(str(candidate).encode("utf-8")) <= 95:
        return candidate, None
    fallback_dir = Path(tempfile.mkdtemp(prefix="sdm-ios-"))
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
    except (PermissionError, OSError):
        return False
    return False


def _start_parent_watcher(
    stop_event: threading.Event,
    on_parent_gone: Any,
    *,
    expected_parent_pid: int | None = None,
) -> threading.Thread:
    initial_ppid = os.getppid()
    watch_pid = expected_parent_pid if expected_parent_pid is not None else initial_ppid

    def _watch() -> None:
        while not stop_event.is_set():
            current_ppid = os.getppid()
            if (
                initial_ppid <= 1
                or current_ppid != initial_ppid
                or (watch_pid > 1 and _pid_is_dead(watch_pid))
            ):
                on_parent_gone("parent_gone")
                return
            stop_event.wait(_PARENT_WATCH_INTERVAL_S)

    thread = threading.Thread(target=_watch, name="ios-sim-parent-watch", daemon=True)
    thread.start()
    return thread


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SoiaDeck ios-simulator subprocess runtime")
    parser.add_argument("--data-dir", default=os.environ.get("PLUGIN_DATA_DIR", "."))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PLUGIN_BIND_PORT", "0")))
    parser.add_argument("--notification-url", default="")
    parser.add_argument("--frame-fps", type=int, default=DEFAULT_FRAME_FPS)
    parser.add_argument("--idle-timeout-s", type=int, default=DEFAULT_IDLE_TIMEOUT_S)
    parser.add_argument("--shutdown-hard-exit-s", type=float, default=_SHUTDOWN_HARD_EXIT_S)
    args = parser.parse_args(argv)

    data_root = Path(args.data_dir).resolve()
    data_root.mkdir(parents=True, exist_ok=True)
    config_dir = Path(os.environ.get("PLUGIN_CONFIG_DIR") or (data_root / "config")).resolve()
    runtime_dir = Path(os.environ.get("PLUGIN_RUNTIME_DIR") or (data_root / "runtime")).resolve()
    startup_settings = _load_startup_settings(config_dir)

    frame_fps = args.frame_fps
    if isinstance(startup_settings.get("frame_fps"), int) and not isinstance(startup_settings.get("frame_fps"), bool):
        frame_fps = int(startup_settings["frame_fps"])
    idle_timeout_s = args.idle_timeout_s
    if isinstance(startup_settings.get("idle_timeout_s"), int) and not isinstance(startup_settings.get("idle_timeout_s"), bool):
        idle_timeout_s = int(startup_settings["idle_timeout_s"])

    host = os.environ.get("PLUGIN_BIND_HOST", "127.0.0.1")
    port_file_env = os.environ.get("PLUGIN_PORT_FILE", "").strip()
    port_file = Path(port_file_env) if port_file_env else None
    proxy_token = os.environ.pop("PLUGIN_PROXY_TOKEN", "")
    bridge_token = os.environ.pop("SOIADECK_IOS_SIM_MCP_BRIDGE_TOKEN", "").strip()

    ledger = SimulatorProcessLedger(data_root)
    ledger.cleanup_stale_recordings()

    backend = XcrunSimctlBackend()
    input_driver = MacosSimulatorInputDriver(backend)
    takeover = TakeoverStateMachine()
    sink = DaemonHttpNotificationSink.from_env(base_url=args.notification_url, fail_open=True)
    notifications = TakeoverNotificationBridge(sink=sink)

    manager = SimulatorSessionManager(
        backend=backend,
        input_driver=input_driver,
        takeover=takeover,
        ledger=ledger,
        data_root=data_root,
        frame_fps=frame_fps,
        idle_timeout_s=idle_timeout_s,
    )
    manager.reconcile_recordings_quota()
    dispatcher = IosSimMcpDispatcher(
        manager=manager,
        takeover=takeover,
        notifications=notifications,
    )
    token_store = InMemoryTokenStore()
    socket_target, fallback_sock_dir = _resolve_mcp_socket_target(runtime_dir)
    uds_server = IosSimUdsServer(
        dispatcher=dispatcher,
        token_store=token_store,
        socket_path=socket_target,
        bridge_token=bridge_token,
    )
    mcp_socket_path = uds_server.start()
    socket_pointer_file = runtime_dir / "mcp.socket-path"
    _write_socket_pointer_atomic(socket_pointer_file, mcp_socket_path)

    http_rt = IosSimHttpRuntime(
        manager=manager,
        takeover=takeover,
        notifications=notifications,
        proxy_token=proxy_token,
    )
    server = IosSimThreadingHTTPServer((host, int(args.port)), IosSimRequestHandler, http_rt)
    port = int(server.server_address[1])
    if port_file is not None:
        write_port_file_atomic(port_file, port)

    print(
        json.dumps(
            {
                "event": "ready",
                "port": port,
                "mcp_socket": mcp_socket_path,
                "health": manager.health_payload(),
            }
        ),
        flush=True,
    )

    stop_event = threading.Event()
    shutdown_lock = threading.Lock()
    shutdown_started = False

    def _request_shutdown(_reason: str) -> None:
        nonlocal shutdown_started
        with shutdown_lock:
            if shutdown_started:
                return
            shutdown_started = True
        stop_event.set()
        http_rt.shutdown_event.set()

        def _hard_deadline() -> None:
            time.sleep(max(0.5, float(args.shutdown_hard_exit_s)))
            os._exit(0)

        threading.Thread(target=_hard_deadline, name="ios-sim-shutdown-deadline", daemon=True).start()

        def _graceful() -> None:
            server.shutdown()

        threading.Thread(target=_graceful, name="ios-sim-shutdown", daemon=True).start()

    def _handle_signal(_signum: int, _frame: Any) -> None:
        _request_shutdown("signal")

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    _start_parent_watcher(
        stop_event,
        _request_shutdown,
        expected_parent_pid=_parse_positive_pid(os.environ.get("PLUGIN_PARENT_PID")),
    )
    try:
        server.serve_forever()
    finally:
        stop_event.set()
        http_rt.shutdown_event.set()
        server.server_close()
        uds_server.stop()
        manager.shutdown_all(shutdown_managed_devices=True)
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
