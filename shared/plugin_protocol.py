"""Pure-stdlib subprocess protocol helpers shared by official SoiaDeck plugins."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import json
import os
from pathlib import Path
import threading
from typing import Any
import urllib.parse

PLUGIN_ENV_PREFIX = "SOIADECK_PLUGIN_"
FORBIDDEN_CHILD_ENV_PREFIX = "SOIADECK_"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_posix() -> bool:
    return os.name != "nt"


def read_plugin_env(
    name: str,
    *,
    legacy_name: str | None = None,
    pop: bool = False,
    environ: Mapping[str, str] | None = None,
) -> str:
    """Read a SOIADECK_PLUGIN_* variable with optional fallback to a legacy name."""
    full_name = name if name.startswith(PLUGIN_ENV_PREFIX) else f"{PLUGIN_ENV_PREFIX}{name}"
    env = os.environ if environ is None else environ
    if pop:
        if not isinstance(env, os._Environ) and not hasattr(env, "pop"):
            raise TypeError("pop=True requires a mutable environment mapping")
        mut_env: Any = env
        primary = str(mut_env.pop(full_name, "") or "").strip()
        legacy = str(mut_env.pop(legacy_name, "") or "").strip() if legacy_name else ""
        return primary or legacy
    primary = str(env.get(full_name, "") or "").strip()
    if primary:
        return primary
    if legacy_name:
        return str(env.get(legacy_name, "") or "").strip()
    return ""


def purge_soiadeck_env(environ: dict[str, str] | os._Environ[str] | None = None) -> None:
    """Remove all SOIADECK_* environment variables including SOIADECK_PLUGIN_*."""
    env = os.environ if environ is None else environ
    for key in [k for k in list(env) if k.startswith(FORBIDDEN_CHILD_ENV_PREFIX)]:
        env.pop(key, None)


def sanitized_subprocess_env(
    source: Mapping[str, str] | None = None,
    *,
    strip_keys: frozenset[str] = frozenset({"PLUGIN_PROXY_TOKEN"}),
    strip_proxy_token_suffix: bool = False,
) -> dict[str, str]:
    """Return a copy of the environment without SOIADECK_* or plugin tokens."""
    raw = os.environ if source is None else source
    cleaned: dict[str, str] = {}
    for key, value in raw.items():
        if key in strip_keys:
            continue
        if key.upper().startswith(FORBIDDEN_CHILD_ENV_PREFIX):
            continue
        if strip_proxy_token_suffix and key.endswith("_PROXY_TOKEN"):
            continue
        cleaned[key] = value
    return cleaned


def validate_loopback_http_url(raw_url: str, *, field_name: str) -> str:
    """Require any callback URL to use plain HTTP on a literal loopback host."""
    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"{field_name} must not contain control characters")
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() != "http":
        raise ValueError(f"{field_name} must use http:// on a loopback host")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"{field_name} must not include URL credentials")
    host = (parsed.hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        raise ValueError(f"{field_name} must target a loopback host (127.0.0.1, localhost, or ::1)")
    return cleaned


def atomic_write_bytes(target: Path, payload: bytes, *, mode: int = 0o600) -> None:
    """Atomically write a private file with fsync before rename."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        view = memoryview(payload)
        sent = 0
        while sent < len(payload):
            sent += os.write(fd, view[sent:])
        os.fsync(fd)
    finally:
        os.close(fd)
    if is_posix():
        os.chmod(tmp, mode)
    os.replace(tmp, target)


def atomic_write_json(target: Path, doc: Any, *, mode: int = 0o600) -> None:
    """Atomically write a compact UTF-8 JSON document."""
    payload = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    atomic_write_bytes(target, payload, mode=mode)


def write_port_file_atomic(port_file: Path, port: int) -> None:
    """Atomically write the plugin HTTP bind port announcement file with 0600 mode."""
    atomic_write_bytes(port_file, (json.dumps({"port": int(port)}) + "\n").encode("utf-8"), mode=0o600)


def write_socket_pointer_atomic(pointer_file: Path, socket_path: str) -> None:
    """Atomically write the active MCP endpoint pointer file with 0600 mode."""
    atomic_write_bytes(pointer_file, socket_path.encode("utf-8") + b"\n", mode=0o600)


def parse_positive_pid(raw: str | None) -> int | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned.isdigit():
        return None
    val = int(cleaned)
    return val if val > 1 else None


def pid_is_dead(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (PermissionError, OSError):
        return False
    return False


def start_parent_watcher(
    stop_event: threading.Event,
    on_parent_gone: Callable[[str], Any],
    *,
    expected_parent_pid: int | None = None,
    interval_s: float = 0.5,
    thread_name: str = "plugin-parent-watch",
) -> threading.Thread:
    """Monitor the parent PID and trigger clean shutdown if the host exits."""
    initial_ppid = os.getppid()
    watch_pid = expected_parent_pid if expected_parent_pid is not None else initial_ppid

    def _watch() -> None:
        while not stop_event.is_set():
            current_ppid = os.getppid()
            if (
                initial_ppid <= 1
                or current_ppid != initial_ppid
                or (watch_pid > 1 and pid_is_dead(watch_pid))
            ):
                on_parent_gone("parent_gone")
                return
            stop_event.wait(interval_s)

    thread = threading.Thread(target=_watch, name=thread_name, daemon=True)
    thread.start()
    return thread
