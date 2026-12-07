"""Pure-stdlib CDP pipe transport and protocol interface for P1-4."""

from __future__ import annotations

import json
import os
import queue
import selectors
import threading
import time
from typing import Any, Callable, Protocol


class CdpTimeoutError(TimeoutError):
    """Raised when a CDP command does not receive a response within timeout."""


class CdpCommandError(RuntimeError):
    """Raised when CDP returns a JSON-RPC error object."""

    def __init__(self, method: str, code: int | None, message: str) -> None:
        super().__init__(f"CDP {method} failed ({code}): {message}")
        self.method = method
        self.code = code


class CdpTransportPort(Protocol):
    """Minimal CDP transport interface shared between pipe engine and P1-4 handlers."""

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        cdp_session_id: str | None = None,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        """Send one CDP JSON-RPC command and await its result."""
        ...

    def subscribe_event(
        self, method: str, callback: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Register an event callback and return an unsubscribe callable."""
        ...


class PipeCdpTransport:
    """NUL-delimited JSON-RPC transport over Chromium --remote-debugging-pipe FDs."""

    def __init__(
        self,
        read_fd: int,
        write_fd: int,
        *,
        close_fds: bool = True,
    ) -> None:
        self._read_fd = read_fd
        self._write_fd = write_fd
        self._close_fds = close_fds
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, tuple[threading.Event, dict[str, Any]]] = {}
        self._listeners: dict[str, list[Callable[[dict[str, Any]], None]]] = {}
        self._closed = False
        self._rx_buf = bytearray()
        self._event_queue: queue.SimpleQueue[tuple[list[Callable[[dict[str, Any]], None]], dict[str, Any]] | None] = (
            queue.SimpleQueue()
        )
        self._event_thread = threading.Thread(
            target=self._event_loop, name="cdp-pipe-events", daemon=True
        )
        self._event_thread.start()
        self._reader_thread = threading.Thread(
            target=self._read_loop, name="cdp-pipe-reader", daemon=True
        )
        self._reader_thread.start()

    def _event_loop(self) -> None:
        while True:
            item = self._event_queue.get()
            if item is None:
                return
            callbacks, payload = item
            for cb in callbacks:
                try:
                    cb(payload)
                except Exception:  # noqa: BLE001 - listener isolation
                    continue

    def _read_loop(self) -> None:
        sel = selectors.DefaultSelector()
        try:
            sel.register(self._read_fd, selectors.EVENT_READ)
            while not self._closed:
                events = sel.select(timeout=0.25)
                if not events:
                    continue
                chunk = os.read(self._read_fd, 65536)
                if not chunk:
                    break
                self._rx_buf.extend(chunk)
                while True:
                    nul_idx = self._rx_buf.find(b"\x00")
                    if nul_idx < 0:
                        break
                    raw_msg = bytes(self._rx_buf[:nul_idx])
                    del self._rx_buf[: nul_idx + 1]
                    if not raw_msg:
                        continue
                    try:
                        msg = json.loads(raw_msg.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        continue
                    if isinstance(msg, dict):
                        self._dispatch_message(msg)
        except OSError:
            pass
        finally:
            try:
                sel.close()
            except OSError:
                pass
            self._fail_pending_on_close()

    def _fail_pending_on_close(self) -> None:
        with self._state_lock:
            self._closed = True
            pending = list(self._pending.values())
            self._pending.clear()
        for ev, box in pending:
            box["error"] = {"code": -32000, "message": "CDP pipe closed"}
            ev.set()
        self._event_queue.put(None)

    def _dispatch_message(self, msg: dict[str, Any]) -> None:
        if "id" in msg and isinstance(msg["id"], int):
            msg_id = msg["id"]
            with self._state_lock:
                waiter = self._pending.pop(msg_id, None)
            if waiter is not None:
                ev, box = waiter
                if "error" in msg:
                    box["error"] = msg["error"]
                else:
                    box["result"] = msg.get("result") or {}
                ev.set()
            return

        method = msg.get("method")
        if not isinstance(method, str):
            return
        payload = {
            "method": method,
            "params": msg.get("params") or {},
            "sessionId": msg.get("sessionId"),
        }
        with self._state_lock:
            callbacks = list(self._listeners.get(method, ()))
        if callbacks:
            self._event_queue.put((callbacks, payload))

    def subscribe_event(
        self, method: str, callback: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        with self._state_lock:
            bucket = self._listeners.setdefault(method, [])
            bucket.append(callback)

        def _unsubscribe() -> None:
            with self._state_lock:
                items = self._listeners.get(method)
                if items and callback in items:
                    items.remove(callback)

        return _unsubscribe

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        cdp_session_id: str | None = None,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        with self._state_lock:
            if self._closed:
                raise CdpCommandError(method, -32000, "CDP pipe closed")
            cmd_id = self._next_id
            self._next_id += 1
            ev = threading.Event()
            box: dict[str, Any] = {}
            self._pending[cmd_id] = (ev, box)

        frame: dict[str, Any] = {"id": cmd_id, "method": method, "params": params or {}}
        if cdp_session_id:
            frame["sessionId"] = cdp_session_id
        encoded = json.dumps(frame, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\x00"
        try:
            with self._write_lock:
                view = memoryview(encoded)
                sent = 0
                while sent < len(encoded):
                    written = os.write(self._write_fd, view[sent:])
                    if written <= 0:
                        raise OSError("short pipe write")
                    sent += written
        except OSError as exc:
            with self._state_lock:
                self._pending.pop(cmd_id, None)
            raise CdpCommandError(method, -32000, f"CDP pipe write failed: {type(exc).__name__}") from exc

        deadline = time.monotonic() + max(0.05, timeout_s)
        while not ev.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                with self._state_lock:
                    self._pending.pop(cmd_id, None)
                raise CdpTimeoutError(f"CDP {method} timed out after {timeout_s}s")
            ev.wait(timeout=min(0.2, remaining))

        if "error" in box:
            err = box["error"] if isinstance(box["error"], dict) else {}
            raise CdpCommandError(
                method,
                err.get("code"),
                str(err.get("message") or "CDP command failed"),
            )
        result = box.get("result")
        return result if isinstance(result, dict) else {}

    def close(self) -> None:
        self._fail_pending_on_close()
        if self._close_fds:
            for fd in (self._read_fd, self._write_fd):
                try:
                    os.close(fd)
                except OSError:
                    pass
