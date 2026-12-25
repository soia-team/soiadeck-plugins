"""Pure-stdlib FD 3/4 anonymous-pipe CDP transport (--remote-debugging-pipe)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import fcntl
import json
import os
import selectors
import signal
import subprocess
import threading
import time
from typing import Any

from .errors import BrowserEngineError

FORBIDDEN_ENV_PREFIX = "SOIADECK_"
FORBIDDEN_CHROMIUM_FLAGS = (
    "--remote-debugging-port",
    "--ignore-certificate-errors",
    "--ignore-certificate-errors-spki-list",
)

SAFE_BASE_ENV_KEYS = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "TMPDIR",
        "TEMP",
        "TMP",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "DISPLAY",
        "XDG_RUNTIME_DIR",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
    }
)
PROXY_ENV_KEYS = frozenset(
    {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "all_proxy",
    }
)


def sanitize_child_env(
    source: Mapping[str, str] | None = None,
    *,
    allow_proxy_env: bool = False,
    home_override: str | None = None,
) -> dict[str, str]:
    """Allowlist minimal OS env for Chromium, stripping all SOIADECK_* internals."""
    raw = os.environ if source is None else source
    allowed = SAFE_BASE_ENV_KEYS | (PROXY_ENV_KEYS if allow_proxy_env else frozenset())
    cleaned = {
        key: val
        for key, val in raw.items()
        if isinstance(val, str)
        and key in allowed
        and not key.upper().startswith(FORBIDDEN_ENV_PREFIX)
    }
    if home_override:
        cleaned["HOME"] = home_override
    return cleaned


def validate_chromium_cmdline(argv: Sequence[str]) -> list[str]:
    """Enforce --remote-debugging-pipe and forbid TCP debug ports or cert bypass flags."""
    args = [str(item) for item in argv]
    if "--remote-debugging-pipe" not in args:
        raise BrowserEngineError(
            "browser.runtime_incompatible",
            "Chromium launch arguments missing required --remote-debugging-pipe.",
        )
    for item in args:
        lower = item.lower().split("=", 1)[0]
        if lower in FORBIDDEN_CHROMIUM_FLAGS or lower.startswith("--remote-debugging-port"):
            raise BrowserEngineError(
                "browser.runtime_incompatible",
                f"Forbidden Chromium flag rejected: {lower}",
            )
    return args


class CdpPipeClient:
    """Bidirectional NUL-delimited JSON-RPC client over Chromium FD 3/4 pipe."""

    def __init__(
        self,
        command: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        allow_proxy_env: bool = False,
        cwd: str | None = None,
        on_event: Callable[[str, dict[str, Any], str | None], None] | None = None,
    ) -> None:
        self._argv = validate_chromium_cmdline(command)
        self._env = sanitize_child_env(env, allow_proxy_env=allow_proxy_env)
        self._cwd = cwd
        self._on_event = on_event
        self._proc: subprocess.Popen[bytes] | None = None
        self._write_fd: int | None = None
        self._read_fd: int | None = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._next_id = 1
        self._closed = False
        self._stderr_thread: threading.Thread | None = None
        self._reader_thread: threading.Thread | None = None

    @property
    def pid(self) -> int | None:
        """Return spawned Chromium child PID when running."""
        return self._proc.pid if self._proc is not None else None

    @property
    def returncode(self) -> int | None:
        """Poll Chromium subprocess return code."""
        return self._proc.poll() if self._proc is not None else None

    def start(self) -> None:
        """Spawn Chromium with pipe FDs mapped to FD 3 (in) and FD 4 (out)."""
        if self._proc is not None:
            return
        c_read_fd, p_write_fd = os.pipe()
        p_read_fd, c_write_fd = os.pipe()
        for fd in (c_read_fd, p_write_fd, p_read_fd, c_write_fd):
            os.set_inheritable(fd, False)
        os.set_inheritable(c_read_fd, True)
        os.set_inheritable(c_write_fd, True)

        def _setup_child_fds() -> None:
            # Move pipe ends to temporary descriptors >= 10 before dup2 onto 3 and 4
            # so existing low FDs never collide regardless of parent descriptor layout.
            tmp_r = fcntl.fcntl(c_read_fd, fcntl.F_DUPFD, 10)
            tmp_w = fcntl.fcntl(c_write_fd, fcntl.F_DUPFD, 10)
            os.close(c_read_fd)
            if c_write_fd != c_read_fd:
                os.close(c_write_fd)
            os.dup2(tmp_r, 3)
            os.dup2(tmp_w, 4)
            os.close(tmp_r)
            os.close(tmp_w)
            os.set_inheritable(3, True)
            os.set_inheritable(4, True)

        try:
            self._proc = subprocess.Popen(
                self._argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                env=self._env,
                cwd=self._cwd,
                shell=False,
                close_fds=True,
                pass_fds=(3, 4),
                start_new_session=True,
                preexec_fn=_setup_child_fds,
            )
        except OSError as exc:
            for fd in (c_read_fd, p_write_fd, p_read_fd, c_write_fd):
                try:
                    os.close(fd)
                except OSError:
                    pass
            raise BrowserEngineError(
                "browser.runtime_incompatible",
                f"Failed to launch Chromium pipe subprocess: {type(exc).__name__}",
            ) from exc

        os.close(c_read_fd)
        os.close(c_write_fd)
        self._write_fd = p_write_fd
        self._read_fd = p_read_fd
        if self._proc.stderr is not None:
            def _drain_stderr(stream=self._proc.stderr) -> None:
                try:
                    while stream.read(4096):
                        pass
                except (OSError, ValueError):
                    pass
                finally:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self._stderr_thread = threading.Thread(
                target=_drain_stderr, name="cdp-stderr-drain", daemon=True
            )
            self._stderr_thread.start()
        self._reader_thread = threading.Thread(
            target=self._read_loop,
            name="cdp-pipe-reader",
            daemon=True,
        )
        self._reader_thread.start()

    def send_async(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        session_id: str | None = None,
    ) -> None:
        """Send one CDP command frame over FD 3 without blocking the reader loop."""
        if self._closed or self._write_fd is None:
            return
        with self._pending_lock:
            msg_id = self._next_id
            self._next_id += 1
        payload: dict[str, Any] = {"id": msg_id, "method": method}
        if params is not None:
            payload["params"] = dict(params)
        if session_id:
            payload["sessionId"] = session_id
        frame = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\x00"
        try:
            with self._write_lock:
                if self._write_fd is None:
                    return
                view = memoryview(frame)
                written = 0
                while written < len(frame):
                    written += os.write(self._write_fd, view[written:])
        except OSError:
            pass

    def call(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        session_id: str | None = None,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """Send one CDP command frame over FD 3 and wait for its matching response."""
        if self._closed or self._write_fd is None:
            raise BrowserEngineError("browser.runtime_incompatible", "CDP pipe transport is closed.")

        done = threading.Event()
        holder: dict[str, Any] = {}
        with self._pending_lock:
            msg_id = self._next_id
            self._next_id += 1
            self._pending[msg_id] = (done, holder)

        payload: dict[str, Any] = {"id": msg_id, "method": method}
        if params is not None:
            payload["params"] = dict(params)
        if session_id:
            payload["sessionId"] = session_id

        frame = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\x00"
        try:
            with self._write_lock:
                if self._write_fd is None:
                    raise OSError("pipe closed")
                view = memoryview(frame)
                written = 0
                while written < len(frame):
                    written += os.write(self._write_fd, view[written:])
        except OSError as exc:
            with self._pending_lock:
                self._pending.pop(msg_id, None)
            raise BrowserEngineError(
                "browser.runtime_incompatible",
                f"Failed to write CDP pipe frame: {type(exc).__name__}",
            ) from exc

        if not done.wait(timeout):
            with self._pending_lock:
                self._pending.pop(msg_id, None)
            raise BrowserEngineError(
                "timeout",
                f"Timed out waiting for CDP response to {method}.",
                retryable=True,
                details={"method": method},
            )

        if "transport_error" in holder:
            raise BrowserEngineError(
                "browser.runtime_incompatible",
                str(holder["transport_error"]),
            )
        if "error" in holder and isinstance(holder["error"], Mapping):
            err = holder["error"]
            raise BrowserEngineError(
                "navigation_failed",
                str(err.get("message") or f"CDP call {method} returned error."),
                retryable=False,
                details={"cdp_code": err.get("code"), "method": method},
            )
        result = holder.get("result")
        return dict(result) if isinstance(result, Mapping) else {}

    def _read_loop(self) -> None:
        read_fd = self._read_fd
        if read_fd is None:
            return
        selector = selectors.DefaultSelector()
        selector.register(read_fd, selectors.EVENT_READ)
        buf = bytearray()
        try:
            while not self._closed:
                events = selector.select(timeout=0.5)
                if not events:
                    continue
                chunk = os.read(read_fd, 65536)
                if not chunk:
                    break
                buf.extend(chunk)
                while b"\x00" in buf:
                    idx = buf.index(0)
                    raw_msg = bytes(buf[:idx])
                    del buf[: idx + 1]
                    if not raw_msg:
                        continue
                    try:
                        msg = json.loads(raw_msg.decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    if isinstance(msg, dict):
                        self._dispatch_frame(msg)
        except OSError:
            pass
        finally:
            selector.close()
            self._fail_all_pending("CDP pipe closed unexpectedly.")

    def _dispatch_frame(self, msg: dict[str, Any]) -> None:
        msg_id = msg.get("id")
        if isinstance(msg_id, int):
            with self._pending_lock:
                entry = self._pending.pop(msg_id, None)
            if entry is not None:
                ev, holder = entry
                if "error" in msg:
                    holder["error"] = msg["error"]
                else:
                    holder["result"] = msg.get("result") or {}
                ev.set()
            return
        method = msg.get("method")
        if isinstance(method, str) and self._on_event is not None:
            params = msg.get("params")
            sid = msg.get("sessionId")
            self._on_event(
                method,
                dict(params) if isinstance(params, Mapping) else {},
                str(sid) if isinstance(sid, str) and sid else None,
            )

    def _fail_all_pending(self, reason: str) -> None:
        with self._pending_lock:
            items = list(self._pending.values())
            self._pending.clear()
        for ev, holder in items:
            holder["transport_error"] = reason
            ev.set()

    def _signal_process_group(self, proc: subprocess.Popen[bytes], signum: signal.Signals) -> None:
        try:
            os.killpg(proc.pid, signum)
        except ProcessLookupError:
            return
        except OSError:
            try:
                proc.send_signal(signum)
            except OSError:
                pass

    def close(self, *, grace_s: float = 2.0) -> None:
        """Terminate the isolated Chromium process group and close all pipe descriptors."""
        if self._closed:
            return
        self._closed = True
        self._fail_all_pending("CDP pipe shutting down.")
        proc = self._proc
        if proc is not None:
            if proc.poll() is None:
                self._signal_process_group(proc, signal.SIGTERM)
                deadline = time.monotonic() + max(0.1, grace_s)
                while proc.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
            # Send SIGKILL to the whole process group to clear any lingering helpers even if the leader exited.
            self._signal_process_group(proc, signal.SIGKILL)
            if proc.poll() is None:
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
        for attr in ("_write_fd", "_read_fd"):
            fd = getattr(self, attr)
            setattr(self, attr, None)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        if self._stderr_thread is not None and self._stderr_thread.is_alive():
            self._stderr_thread.join(timeout=0.5)
        if proc is not None and proc.stderr is not None and not proc.stderr.closed:
            try:
                proc.stderr.close()
            except (OSError, ValueError):
                pass
