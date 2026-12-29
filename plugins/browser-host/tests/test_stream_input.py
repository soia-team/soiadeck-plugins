"""Pure-stdlib unit and live HTTP/SSE tests for browser-host streaming and input backend."""

from __future__ import annotations

import http.client
import json
import os
import queue
import selectors
import stat
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any, Callable

_PLUGIN_DIR = Path(__file__).resolve().parents[1]
_BACKEND_DIR = _PLUGIN_DIR / "backend"
if str(_PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_DIR))
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from backend.mcp_takeover_service import P13BrowserService  # noqa: E402
from backend.security_policy import UrlSecurityPolicy  # noqa: E402

from session_runtime import (  # noqa: E402
    BrowserHostP14Runtime,
    CdpCommandError,
    CdpTimeoutError,
    LatestFrameSlot,
    SessionRegistry,
    start_session_http_server,
    strip_url_query_and_fragment,
)


class _SyntheticPipeCdpPeer:
    """Simulated Chromium --remote-debugging-pipe endpoint speaking NUL-delimited JSON-RPC."""

    def __init__(self) -> None:
        self._h2c_r, self._h2c_w = os.pipe()
        self._c2h_r, self._c2h_w = os.pipe()
        os.set_blocking(self._h2c_r, False)
        os.set_blocking(self._h2c_w, False)
        os.set_blocking(self._c2h_r, False)
        os.set_blocking(self._c2h_w, False)
        self._lock = threading.Lock()
        self._stop = False
        self._buf = bytearray()
        self.calls: list[dict[str, object]] = []
        self.hit_test_value: dict[str, object] = {
            "has_selection": False,
            "can_paste": False,
            "link_url": None,
        }
        self.nav_history: dict[str, object] = {
            "currentIndex": 1,
            "entries": [{"id": 10, "url": "https://a.example"}, {"id": 11, "url": "https://b.example"}],
        }
        self._cond = threading.Condition()
        self._thread = threading.Thread(target=self._loop, name="synthetic-cdp-peer", daemon=True)
        self._thread.start()

    def client_fds(self) -> tuple[int, int]:
        return self._c2h_r, self._h2c_w

    def close(self) -> None:
        self._stop = True
        self._thread.join(timeout=2.0)
        for fd in (self._h2c_r, self._c2h_w):
            try:
                os.close(fd)
            except OSError:
                pass

    def wait_for_call(self, method: str, *, min_count: int = 1, timeout_s: float = 3.0) -> list[dict[str, object]]:
        deadline = time.monotonic() + timeout_s
        with self._cond:
            while time.monotonic() < deadline:
                matched = [c for c in self.calls if c["method"] == method]
                if len(matched) >= min_count:
                    return matched
                self._cond.wait(timeout=0.05)
        return [c for c in self.calls if c["method"] == method]

    def emit_event(self, method: str, params: dict[str, object], *, cdp_session_id: str | None = None) -> None:
        msg: dict[str, object] = {"method": method, "params": params}
        if cdp_session_id is not None:
            msg["sessionId"] = cdp_session_id
        self._write_frame(msg)

    def _write_frame(self, payload: dict[str, object]) -> None:
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\0"
        with self._lock:
            view = memoryview(raw)
            sent = 0
            while sent < len(raw):
                try:
                    n = os.write(self._c2h_w, view[sent:])
                    sent += n
                except BlockingIOError:
                    time.sleep(0.002)

    def _loop(self) -> None:
        sel = selectors.DefaultSelector()
        sel.register(self._h2c_r, selectors.EVENT_READ)
        try:
            while not self._stop:
                for _key, _mask in sel.select(timeout=0.05):
                    while True:
                        try:
                            chunk = os.read(self._h2c_r, 65536)
                        except BlockingIOError:
                            break
                        if not chunk:
                            return
                        self._buf.extend(chunk)
                        self._drain_buf()
        finally:
            sel.close()

    def _drain_buf(self) -> None:
        while True:
            idx = self._buf.find(b"\0")
            if idx < 0:
                return
            frame = bytes(self._buf[:idx])
            del self._buf[: idx + 1]
            if not frame:
                continue
            msg = json.loads(frame.decode("utf-8"))
            method = str(msg.get("method") or "")
            params = msg.get("params") or {}
            msg_id = msg.get("id")
            with self._cond:
                self.calls.append({"method": method, "params": params, "sessionId": msg.get("sessionId")})
                self._cond.notify_all()
            result: dict[str, object] = {}
            if method == "Runtime.evaluate":
                result = {"result": {"type": "object", "value": dict(self.hit_test_value)}}
            elif method == "Page.getNavigationHistory":
                result = dict(self.nav_history)
            elif method == "Page.captureScreenshot":
                result = {"data": "cmVzaXplZC1qcGVn"}
            if msg_id is not None:
                self._write_frame({"id": msg_id, "result": result})


class _SyntheticPipeCdpTransport:
    """Test-only NUL-delimited JSON-RPC pipe client paired with _SyntheticPipeCdpPeer."""

    def __init__(self, read_fd: int, write_fd: int, *, close_fds: bool = True) -> None:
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
        self._event_thread = threading.Thread(target=self._event_loop, daemon=True)
        self._event_thread.start()
        self._reader_thread = threading.Thread(target=self._read_loop, daemon=True)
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
                except Exception:  # noqa: BLE001 - isolate test event listeners
                    continue

    def _read_loop(self) -> None:
        sel = selectors.DefaultSelector()
        try:
            sel.register(self._read_fd, selectors.EVENT_READ)
            while not self._closed:
                if not sel.select(timeout=0.25):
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
            with self._state_lock:
                waiter = self._pending.pop(msg["id"], None)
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
        payload = {"method": method, "params": msg.get("params") or {}, "sessionId": msg.get("sessionId")}
        with self._state_lock:
            callbacks = list(self._listeners.get(method, ()))
        if callbacks:
            self._event_queue.put((callbacks, payload))

    def subscribe_event(self, method: str, callback: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        with self._state_lock:
            self._listeners.setdefault(method, []).append(callback)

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
            raise CdpCommandError(method, err.get("code"), str(err.get("message") or "CDP command failed"))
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


def _read_sse_events(resp: http.client.HTTPResponse, *, count: int, timeout_s: float = 3.0) -> list[dict[str, str]]:
    events: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    deadline = time.monotonic() + timeout_s
    resp.fp.raw._sock.settimeout(0.2)  # type: ignore[attr-defined]
    buf = ""
    while len(events) < count and time.monotonic() < deadline:
        try:
            chunk = resp.read1(4096).decode("utf-8", errors="replace")
        except TimeoutError:
            continue
        if not chunk:
            break
        buf += chunk
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            line = line.rstrip("\r")
            if line == "":
                if cur:
                    events.append(cur)
                    cur = {}
                    if len(events) >= count:
                        break
            elif line.startswith(":"):
                events.append({"comment": line[1:].strip()})
                if len(events) >= count:
                    break
            elif ":" in line:
                k, v = line.split(":", 1)
                cur[k.strip()] = v.lstrip(" ")
    return events


class BrowserHostP14Tests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "data"
        self.profiles_root = self.data_dir / "profiles"
        self.peer = _SyntheticPipeCdpPeer()
        read_fd, write_fd = self.peer.client_fds()
        self.transport = _SyntheticPipeCdpTransport(read_fd, write_fd, close_fds=True)
        self.registry = SessionRegistry()
        self.runtime = BrowserHostP14Runtime(
            self.transport,
            data_dir=self.data_dir,
            profiles_root=self.profiles_root,
            proxy_token="test-proxy-token",
            keepalive_s=0.15,
            registry=self.registry,
        )
        self.port_file = Path(self.tmp.name) / "plugin.port"
        self.server, _thread = start_session_http_server(
            self.runtime, host="127.0.0.1", port=0, port_file=self.port_file
        )
        self.port = self.server.server_port

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.runtime.close()
        self.peer.close()
        self.tmp.cleanup()

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, object] | None = None,
        *,
        token: str | None = "test-proxy-token",
    ) -> tuple[int, dict[str, object]]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        headers: dict[str, str] = {}
        if token is not None:
            headers["X-SoiaDeck-Proxy-Token"] = token
        raw = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            raw = json.dumps(body).encode("utf-8")
        try:
            conn.request(method, path, body=raw, headers=headers)
            resp = conn.getresponse()
            data = json.loads(resp.read().decode("utf-8"))
            return resp.status, data
        finally:
            conn.close()

    def test_proxy_token_and_health(self) -> None:
        self.assertTrue(self.port_file.is_file())
        self.assertEqual(json.loads(self.port_file.read_text(encoding="utf-8"))["port"], self.port)

        status, body = self._request("GET", "/_internal/health", token="wrong")
        self.assertEqual(status, 403)
        self.assertEqual(body["code"], "auth.proxy_token_invalid")

        status, body = self._request("GET", "/_internal/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])

    def test_sse_stream_backpressure_ack_keepalive_and_stop(self) -> None:
        self.registry.get_or_create("s1", cdp_session_id="cdp-1", mode="agent_active")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        resp = None
        try:
            conn.request(
                "GET",
                "/api/plugins/browser-host/sessions/s1/stream?tier=desktop",
                headers={"X-SoiaDeck-Proxy-Token": "test-proxy-token"},
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            initial = _read_sse_events(resp, count=1)
            self.assertEqual(initial[0]["event"], "state")
            self.assertEqual(json.loads(initial[0]["data"])["mode"], "agent_active")

            starts = self.peer.wait_for_call("Page.startScreencast", min_count=1)
            self.assertEqual(starts[0]["params"]["quality"], 75)
            self.assertEqual(starts[0]["params"]["maxWidth"], 1280)

            for idx in range(1, 6):
                self.peer.emit_event(
                    "Page.screencastFrame",
                    {"sessionId": idx, "data": f"frame-{idx}", "metadata": {"timestamp": idx}},
                    cdp_session_id="cdp-1",
                )

            acks = self.peer.wait_for_call("Page.screencastFrameAck", min_count=5)
            self.assertEqual(len(acks), 5)

            collected = _read_sse_events(resp, count=10, timeout_s=0.45)
            frame_events = [ev for ev in collected if ev.get("event") == "frame"]
            keepalives = [ev for ev in collected if ev.get("comment") == "keepalive"]
            self.assertTrue(frame_events)
            last_frame = json.loads(frame_events[-1]["data"])
            self.assertEqual(last_frame["data"], "frame-5")
            self.assertTrue(keepalives)
        finally:
            if resp is not None:
                resp.close()
            conn.close()

        stops = self.peer.wait_for_call("Page.stopScreencast", min_count=1)
        self.assertGreaterEqual(len(stops), 1)

    def test_input_gate_takeover_handback_and_context_menu(self) -> None:
        self.registry.get_or_create(
            "s2",
            cdp_session_id="cdp-2",
            mode="agent_active",
            viewport_width=1000,
            viewport_height=500,
        )
        for blocked_mode in ("idle", "agent_active", "paused_for_user", "closed"):
            st = self.registry.get("s2")
            assert st is not None
            st.mode = blocked_mode
            status, payload = self._request(
                "POST",
                "/api/plugins/browser-host/sessions/s2/input",
                {"action": "click", "x": 0.5, "y": 0.5},
            )
            self.assertEqual(status, 409)
            self.assertEqual(payload["code"], "browser.takeover_required")
        self.assertEqual([c for c in self.peer.calls if str(c["method"]).startswith("Input.")], [])

        status, payload = self._request(
            "POST", "/api/plugins/browser-host/sessions/s2/control", {"action": "takeover"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["state"]["mode"], "human_takeover")

        status, _ = self._request(
            "POST",
            "/api/plugins/browser-host/input",
            {"session_id": "s2", "action": "click", "x": 0.5, "y": 0.4},
        )
        self.assertEqual(status, 200)
        mouse_calls = self.peer.wait_for_call("Input.dispatchMouseEvent", min_count=2)
        self.assertEqual(mouse_calls[0]["params"]["x"], 500)
        self.assertEqual(mouse_calls[0]["params"]["y"], 200)

        status, _ = self._request(
            "POST",
            "/api/plugins/browser-host/sessions/s2/input",
            {"action": "text", "text": "hello"},
        )
        self.assertEqual(status, 200)
        status, _ = self._request(
            "POST",
            "/api/plugins/browser-host/sessions/s2/input",
            {"action": "nav_back"},
        )
        self.assertEqual(status, 200)
        nav_calls = self.peer.wait_for_call("Page.navigateToHistoryEntry", min_count=1)
        self.assertEqual(nav_calls[0]["params"]["entryId"], 10)

        self.peer.hit_test_value = {
            "has_selection": True,
            "can_paste": True,
            "link_url": "https://docs.example/page?tab=1",
        }
        status, menu = self._request(
            "POST",
            "/api/plugins/browser-host/sessions/s2/context-menu",
            {"x": 0.2, "y": 0.3},
        )
        self.assertEqual(status, 200)
        ids = [item["id"] for item in menu["items"]]
        self.assertEqual(ids, ["copy", "paste", "copy_link_address", "open_external_link"])
        self.assertTrue(all(item["enabled"] for item in menu["items"]))

        self.peer.hit_test_value = {
            "has_selection": False,
            "can_paste": False,
            "link_url": "javascript:alert(1)",
        }
        status, menu_bad = self._request(
            "POST",
            "/api/plugins/browser-host/context-menu",
            {"session_id": "s2", "x": 0.2, "y": 0.3},
        )
        self.assertEqual(status, 200)
        self.assertFalse(menu_bad["items"][2]["enabled"])
        self.assertIsNone(menu_bad["items"][2]["url"])

        status, handback = self._request(
            "POST",
            "/api/plugins/browser-host/sessions/s2/control",
            {"action": "handback", "note": "done logging in"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(handback["state"]["mode"], "agent_active")

        status, blocked = self._request(
            "POST",
            "/api/plugins/browser-host/sessions/s2/input",
            {"action": "click", "x": 0.1, "y": 0.1},
        )
        self.assertEqual(status, 409)
        self.assertEqual(blocked["code"], "browser.takeover_required")

    def test_clear_history_0600_no_query_and_clear_login_data(self) -> None:
        self.assertEqual(
            strip_url_query_and_fragment("https://user:pass@app.example.com/login?token=sec#hash"),
            "https://app.example.com/login",
        )
        self.runtime.history_store.record_visit(
            "https://app.example.com/auth?code=secret123#frag", title="Auth"
        )
        self.runtime.history_store.record_page_state(
            "host-1", "s3", "https://app.example.com/auth?code=secret123#frag", title="Auth"
        )
        self.assertEqual(stat.S_IMODE(self.runtime.history_store.history_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.runtime.history_store.pages_path.stat().st_mode), 0o600)
        disk_text = self.runtime.history_store.history_path.read_text(encoding="utf-8")
        self.assertNotIn("secret123", disk_text)
        self.assertNotIn("frag", disk_text)

        st = self.registry.get_or_create(
            "s3",
            cdp_session_id="cdp-3",
            mode="agent_active",
            url="https://app.example.com/auth",
            evicted_full_url="https://app.example.com/auth?code=secret123",
        )

        status, cleared = self._request("POST", "/api/plugins/browser-host/history/clear", {})
        self.assertEqual(status, 200)
        self.assertTrue(cleared["ok"])
        self.assertIsNone(st.evicted_full_url)
        self.assertEqual(json.loads(self.runtime.history_store.history_path.read_text())["entries"], [])
        self.assertEqual(json.loads(self.runtime.history_store.pages_path.read_text())["pages"], [])
        self.assertGreaterEqual(len(self.peer.wait_for_call("Page.resetNavigationHistory", min_count=1)), 1)

        default_profile = self.profiles_root / "default"
        (default_profile / "Local Storage" / "leveldb").mkdir(parents=True)
        (default_profile / "Cookies").write_text("cookie-db", encoding="utf-8")
        (default_profile / "Default" / "Network").mkdir(parents=True)
        (default_profile / "Default" / "Cookies").write_text("default-cookies", encoding="utf-8")
        (default_profile / "Default" / "Network" / "Cookies").write_text("net-cookies", encoding="utf-8")
        legacy_profile = self.profiles_root / "engine-default"
        (legacy_profile / "Default").mkdir(parents=True)
        (legacy_profile / "Default" / "Cookies").write_text("legacy-cookies", encoding="utf-8")
        other_profile = self.profiles_root / "other"
        other_profile.mkdir(parents=True)
        (other_profile / "Cookies").write_text("keep-me", encoding="utf-8")

        status, err = self._request(
            "POST", "/api/plugins/browser-host/login-data/clear", {"profile_id": "default"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(err["code"], "request.confirmation_required")
        self.assertTrue((default_profile / "Cookies").exists())
        self.assertTrue((default_profile / "Default" / "Cookies").exists())

        status, wiped = self._request(
            "POST",
            "/api/plugins/browser-host/login-data/clear",
            {"profile_id": "default", "confirmed": True},
        )
        self.assertEqual(status, 200)
        self.assertIn("Cookies", wiped["removed_entries"])
        self.assertIn("Default/Cookies", wiped["removed_entries"])
        self.assertFalse((default_profile / "Cookies").exists())
        self.assertFalse((default_profile / "Default" / "Cookies").exists())
        self.assertFalse((default_profile / "Default" / "Network" / "Cookies").exists())
        self.assertFalse((legacy_profile / "Default" / "Cookies").exists())
        self.assertFalse((default_profile / "Local Storage").exists())
        self.assertTrue((other_profile / "Cookies").exists())
        self.assertGreaterEqual(len(self.peer.wait_for_call("Network.clearBrowserCookies", min_count=1)), 1)
        self.assertGreaterEqual(len(self.peer.wait_for_call("Page.reload", min_count=1)), 1)

    def test_latest_frame_slot_drops_stale_and_enforces_mobile_cap(self) -> None:
        slot = LatestFrameSlot(max_b64_bytes=16)
        self.assertFalse(slot.publish("x" * 17, "jpeg", {}))
        self.assertEqual(slot.dropped_total, 1)
        self.assertTrue(slot.publish("f1", "jpeg", {}))
        self.assertTrue(slot.publish("f2", "jpeg", {}))
        frame = slot.take_next(timeout_s=0.1)
        self.assertIsNotNone(frame)
        assert frame is not None
        self.assertEqual(frame.data_b64, "f2")
        self.assertEqual(slot.dropped_total, 2)

    def test_viewport_resize_idempotent_validation_and_frame_push(self) -> None:
        # Calling /viewport before /stream initializes session state instead of returning 404.
        status, pre_init = self._request(
            "POST",
            "/api/plugins/browser-host/sessions/pre-init-vp/viewport",
            {"width": 800, "height": 600},
        )
        self.assertEqual(status, 200)
        self.assertTrue(pre_init["ok"])
        self.assertEqual(pre_init["state"]["viewport"], {"width": 800, "height": 600})
        self.assertEqual(pre_init["state"]["error_code"], "")
        self.assertEqual(pre_init["state"]["error_url"], "")
        self.assertIs(pre_init["state"]["error_exemptable"], False)

        self.registry.get_or_create("s-vp", cdp_session_id="cdp-vp", mode="agent_active")
        invalid_payloads: list[dict[str, object]] = [
            {"width": 319, "height": 600},
            {"width": 2561, "height": 600},
            {"width": 800, "height": 239},
            {"width": 800, "height": 1601},
            {"width": True, "height": 600},
            {"width": 800, "height": False},
            {"width": 800.5, "height": 600},
            {"width": "800", "height": 600},
            {"width": 800, "height": 600, "session_id": "other-session"},
        ]
        for bad_body in invalid_payloads:
            bad_status, bad_resp = self._request(
                "POST",
                "/api/plugins/browser-host/sessions/s-vp/viewport",
                bad_body,
            )
            self.assertEqual(bad_status, 400, f"expected 400 for {bad_body!r}")
            self.assertEqual(bad_resp["code"], "request.invalid_body")

        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5.0)
        resp = None
        try:
            conn.request(
                "GET",
                "/api/plugins/browser-host/sessions/s-vp/stream?tier=desktop",
                headers={"X-SoiaDeck-Proxy-Token": "test-proxy-token"},
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            initial = _read_sse_events(resp, count=1)
            self.assertEqual(initial[0]["event"], "state")
            self.peer.wait_for_call("Page.startScreencast", min_count=1)

            status, ok_resp = self._request(
                "POST",
                "/api/plugins/browser-host/sessions/s-vp/viewport",
                {"width": 640, "height": 920, "session_id": "s-vp"},
            )
            self.assertEqual(status, 200)
            self.assertEqual(ok_resp["ok"], True)
            self.assertEqual(ok_resp["width"], 640)
            self.assertEqual(ok_resp["height"], 920)
            self.assertFalse(ok_resp["unchanged"])
            self.assertEqual(ok_resp["state"]["viewport"], {"width": 640, "height": 920})

            override_calls = self.peer.wait_for_call("Emulation.setDeviceMetricsOverride", min_count=1)
            self.assertEqual(len(override_calls), 1)
            self.assertEqual(override_calls[0]["params"]["width"], 640)
            self.assertEqual(override_calls[0]["params"]["height"], 920)
            shot_calls = self.peer.wait_for_call("Page.captureScreenshot", min_count=1)
            self.assertEqual(len(shot_calls), 1)
            start_calls = self.peer.wait_for_call("Page.startScreencast", min_count=2)
            self.assertEqual(start_calls[-1]["params"]["maxWidth"], 640)
            self.assertEqual(start_calls[-1]["params"]["maxHeight"], 920)

            pushed = _read_sse_events(resp, count=4, timeout_s=0.6)
            state_events = [json.loads(ev["data"]) for ev in pushed if ev.get("event") == "state"]
            frame_events = [json.loads(ev["data"]) for ev in pushed if ev.get("event") == "frame"]
            self.assertTrue(any(s["viewport"] == {"width": 640, "height": 920} for s in state_events))
            self.assertTrue(
                any(
                    f["width"] == 640
                    and f["height"] == 920
                    and f["viewport_width"] == 640
                    and f["viewport_height"] == 920
                    and f["data"] == "cmVzaXplZC1qcGVn"
                    for f in frame_events
                )
            )

            # Idempotent second call with unchanged dimensions skips CDP rebuild/capture
            status2, idem_resp = self._request(
                "POST",
                "/api/plugins/browser-host/sessions/s-vp/viewport",
                {"width": 640, "height": 920},
            )
            self.assertEqual(status2, 200)
            self.assertEqual(idem_resp["ok"], True)
            self.assertEqual(idem_resp["width"], 640)
            self.assertEqual(idem_resp["height"], 920)
            self.assertTrue(idem_resp["unchanged"])
            self.assertEqual(len([c for c in self.peer.calls if c["method"] == "Emulation.setDeviceMetricsOverride"]), 1)
            self.assertEqual(len([c for c in self.peer.calls if c["method"] == "Page.captureScreenshot"]), 1)

            # Works cleanly in human_takeover and updates input coordinate mapping without blocking clicks
            status_tk, _ = self._request("POST", "/api/plugins/browser-host/sessions/s-vp/control", {"action": "takeover"})
            self.assertEqual(status_tk, 200)
            status_vp2, _ = self._request(
                "POST",
                "/api/plugins/browser-host/sessions/s-vp/viewport",
                {"width": 500, "height": 700},
            )
            self.assertEqual(status_vp2, 200)
            status_in, _ = self._request(
                "POST",
                "/api/plugins/browser-host/sessions/s-vp/input",
                {"action": "click", "x": 0.5, "y": 0.5},
            )
            self.assertEqual(status_in, 200)
            mouse_calls = self.peer.wait_for_call("Input.dispatchMouseEvent", min_count=2)
            self.assertEqual(mouse_calls[-1]["params"]["x"], 250)
            self.assertEqual(mouse_calls[-1]["params"]["y"], 350)
        finally:
            if resp is not None:
                resp.close()
            conn.close()

    def test_localhost_exemption_endpoint_enforces_narrow_policy_and_mcp_isolation(self) -> None:
        policy = UrlSecurityPolicy(protected_ports=(24500,))

        def _nav(sid: str, action: str, target_url: str | None, _w: int, _h: int) -> dict[str, object]:
            if action == "goto":
                assert target_url is not None
                policy.validate_url_target(target_url, resource_type="Document", method="GET", session_id=sid)
                return {"url": target_url, "title": "Local Preview", "can_go_back": False, "can_go_forward": False}
            return {}

        runtime = BrowserHostP14Runtime(
            self.transport,
            data_dir=Path(self.tmp.name) / "ex-data",
            proxy_token="test-proxy-token",
            navigate_handler=_nav,
            security_policy=policy,
        )
        ex_srv, _ex_thread = start_session_http_server(runtime, host="127.0.0.1", port=0)
        ex_port = int(ex_srv.server_port)
        policy.add_protected_ports([ex_port])

        def _req(method: str, path: str, body: dict[str, object]) -> tuple[int, dict[str, object]]:
            conn = http.client.HTTPConnection("127.0.0.1", ex_port, timeout=3.0)
            try:
                raw = json.dumps(body).encode("utf-8")
                conn.request(
                    method,
                    path,
                    body=raw,
                    headers={
                        "Content-Type": "application/json",
                        "Content-Length": str(len(raw)),
                        "X-SoiaDeck-Proxy-Token": "test-proxy-token",
                    },
                )
                resp = conn.getresponse()
                return resp.status, json.loads(resp.read().decode("utf-8"))
            finally:
                conn.close()

        try:
            st1, b1 = _req("POST", "/api/plugins/browser-host/sessions/s-dev/navigate", {"action": "goto", "url": "http://127.0.0.1:4173/"})
            self.assertEqual(st1, 403)
            self.assertEqual(b1["code"], "browser.url_blocked")
            err_obj = b1["error"]
            assert isinstance(err_obj, dict)
            self.assertTrue(err_obj["details"]["exemptable"])

            for forbidden in (
                "http://127.0.0.1:5173/",
                f"http://127.0.0.1:{ex_port}/",
                "http://127.0.0.1:24500/",
                "http://192.168.1.20:3000/",
                "http://169.254.169.254/latest/",
                "https://127.0.0.1:4173/",
            ):
                ns, nb = _req("POST", "/api/plugins/browser-host/sessions/s-dev/navigate", {"action": "goto", "url": forbidden})
                self.assertEqual(ns, 403)
                nb_err = nb["error"]
                assert isinstance(nb_err, dict)
                self.assertFalse(nb_err["details"].get("exemptable"), (forbidden, nb))
                gs, _ = _req("POST", "/api/plugins/browser-host/sessions/s-dev/localhost-exemptions", {"action": "grant", "url": forbidden})
                self.assertEqual(gs, 403)

            dyns, _ = _req(
                "POST",
                "/api/plugins/browser-host/sessions/s-dev/localhost-exemptions",
                {"action": "grant", "url": "http://127.0.0.1:38888/", "protected_ports": [38888]},
            )
            self.assertEqual(dyns, 403)

            for bad in (
                {"action": "grant", "url": "http://127.0.0.1:4173/", "session_id": "wrong"},
                {"action": "grant", "host": "127.0.0.1", "port": True},
                {"action": "grant", "host": "127.0.0.1", "port": "4173"},
                {"action": "unknown", "url": "http://127.0.0.1:4173/"},
            ):
                bs, bb = _req("POST", "/api/plugins/browser-host/sessions/s-dev/localhost-exemptions", bad)
                self.assertEqual(bs, 400, bad)
                self.assertEqual(bb["code"], "request.invalid_body")

            gs, gb = _req("POST", "/api/plugins/browser-host/sessions/s-dev/localhost-exemptions", {"action": "grant", "url": "http://127.0.0.1:4173/foo"})
            self.assertEqual(gs, 200)
            self.assertEqual(gb["origin"], "http://127.0.0.1:4173")

            ok_st, _ = _req("POST", "/api/plugins/browser-host/sessions/s-dev/navigate", {"action": "goto", "url": "http://127.0.0.1:4173/foo"})
            self.assertEqual(ok_st, 200)

            other_st, _ = _req("POST", "/api/plugins/browser-host/sessions/s-other/navigate", {"action": "goto", "url": "http://127.0.0.1:4173/foo"})
            self.assertEqual(other_st, 403)

            rv_st, _ = _req("POST", "/api/plugins/browser-host/sessions/s-dev/localhost-exemptions", {"action": "revoke", "url": "http://127.0.0.1:4173/"})
            self.assertEqual(rv_st, 200)
            after_st, _ = _req("POST", "/api/plugins/browser-host/sessions/s-dev/navigate", {"action": "goto", "url": "http://127.0.0.1:4173/foo"})
            self.assertEqual(after_st, 403)

            p13 = P13BrowserService(socket_dir=Path(self.tmp.name) / "uds")
            try:
                tool_provider, _ = p13.workbench_hooks()
                tool_names = [t.get("name", "") for t in tool_provider("s-dev", "codex", "/tmp")]
                self.assertFalse(any("exempt" in str(name) or "localhost" in str(name) for name in tool_names), tool_names)
            finally:
                p13.stop()
        finally:
            ex_srv.shutdown()
            ex_srv.server_close()
            runtime.close()

    def test_state_event_explicitly_emits_cleared_error_fields(self) -> None:
        state = self.registry.get_or_create("s-err-clear")
        state.error_code = "browser.url_blocked"
        state.error_url = "http://127.0.0.1:4173/"
        state.error_exemptable = True
        with_err = state.to_state_event()
        self.assertEqual(with_err["error_code"], "browser.url_blocked")
        self.assertEqual(with_err["error_url"], "http://127.0.0.1:4173/")
        self.assertTrue(with_err["error_exemptable"])

        state.error_code = ""
        cleared = state.to_state_event()
        self.assertIn("error_code", cleared)
        self.assertEqual(cleared["error_code"], "")
        self.assertEqual(cleared["error_url"], "")
        self.assertIs(cleared["error_exemptable"], False)

    def test_refresh_viewport_frame_serializes_stop_start_per_session(self) -> None:
        from backend.session_runtime.screencast_stream import ScreencastRelay

        events_lock = threading.Lock()
        events: list[str] = []

        class _OrderedTransport:
            def call(
                self,
                method: str,
                params: dict[str, object] | None = None,
                *,
                cdp_session_id: str | None = None,
                timeout_s: float = 10.0,
            ) -> dict[str, object]:
                del params, cdp_session_id, timeout_s
                if method in ("Page.stopScreencast", "Page.startScreencast"):
                    with events_lock:
                        events.append(method)
                    time.sleep(0.02)
                if method == "Page.captureScreenshot":
                    return {"data": "ZnJhbWU="}
                return {}

            def subscribe_event(self, method: str, callback: object) -> object:
                del method, callback
                return lambda: None

            def close(self) -> None:
                return None

        relay = ScreencastRelay(_OrderedTransport())
        sub_id, _slot, _states, ok = relay.subscribe("s-lock", tier_name="desktop")
        self.assertTrue(ok)
        events.clear()
        try:
            threads = [
                threading.Thread(
                    target=relay.refresh_viewport_frame,
                    args=("s-lock",),
                    kwargs={"width": 640 + i * 10, "height": 480 + i * 10, "cdp_session_id": "cdp-lock"},
                )
                for i in range(4)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=3.0)
                self.assertFalse(t.is_alive())
            self.assertEqual(
                events,
                ["Page.stopScreencast", "Page.startScreencast"] * 4,
            )
        finally:
            relay.unsubscribe("s-lock", sub_id)
            relay.close()

    def test_main_handback_syncs_active_tab_state_to_p14(self) -> None:
        from http.server import ThreadingHTTPServer
        from types import SimpleNamespace
        from backend.main import _make_handler

        service = P13BrowserService(socket_dir=Path(self.tmp.name) / "hb-uds")
        service.control("s-hb", action="takeover", reason="manual")
        fake_tab = SimpleNamespace(cdp_session_id="cdp-hb", current_url="https://example.org/after")

        class _FakeEngine:
            def touch_activity(self) -> None:
                return None

            def active_tab_for_session(self, session_id: str) -> object | None:
                return fake_tab if session_id == "s-hb" else None

        class _FakeTransport:
            def _history_summary(self, tab: object) -> tuple[str, str, bool, bool]:
                assert tab is fake_tab
                return ("https://example.org/after", "After Handback", True, True)

        runtime = BrowserHostP14Runtime(
            self.transport,
            data_dir=Path(self.tmp.name) / "hb-data",
            proxy_token="",
        )
        runtime.registry.get_or_create("s-hb", mode="human_takeover", url="https://example.org/before")
        sub_id, _slot, _states, _ok = runtime.relay.subscribe("s-hb")
        srv = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            _make_handler(service, _FakeEngine(), runtime, cdp_transport=_FakeTransport()),  # type: ignore[arg-type]
        )
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", int(srv.server_address[1]), timeout=3.0)
            body = json.dumps({"action": "handback", "note": "done"}).encode("utf-8")
            conn.request(
                "POST",
                "/api/plugins/browser-host/sessions/s-hb/control",
                body=body,
                headers={"Content-Type": "application/json", "Content-Length": str(len(body))},
            )
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            resp.read()
            conn.close()

            st = runtime.registry.get("s-hb")
            assert st is not None
            self.assertEqual(st.mode, "agent_active")
            self.assertEqual(st.cdp_session_id, "cdp-hb")
            self.assertEqual(st.url, "https://example.org/after")
            self.assertEqual(st.title, "After Handback")
            self.assertTrue(st.can_go_back)
            self.assertTrue(st.can_go_forward)
            events = runtime.relay.drain_states("s-hb", sub_id)
            self.assertTrue(
                any(
                    ev.get("url") == "https://example.org/after"
                    and ev.get("can_go_back") is True
                    and ev.get("can_go_forward") is True
                    for ev in events
                )
            )
        finally:
            runtime.relay.unsubscribe("s-hb", sub_id)
            srv.shutdown()
            srv.server_close()
            runtime.close()
            service.stop()

    def test_screencast_frame_ack_uses_async_transport(self) -> None:
        from backend.session_runtime.screencast_stream import ScreencastRelay

        async_calls: list[tuple[str, dict | None, str | None]] = []
        sync_calls: list[str] = []

        class _AsyncAwareTransport:
            def __init__(self) -> None:
                self.cb = None

            def call(self, method: str, params=None, *, cdp_session_id=None, timeout_s: float = 10.0):
                sync_calls.append(method)
                if method == "Page.screencastFrameAck":
                    raise AssertionError("screencastFrameAck must not block synchronously when send_async is available")
                return {}

            def send_async(self, method: str, params=None, *, cdp_session_id=None) -> None:
                async_calls.append((method, params, cdp_session_id))

            def subscribe_event(self, method: str, callback):
                if method == "Page.screencastFrame":
                    self.cb = callback
                return lambda: None

        tr = _AsyncAwareTransport()
        relay = ScreencastRelay(tr)
        assert tr.cb is not None
        tr.cb({"method": "Page.screencastFrame", "sessionId": "cdp-1", "params": {"sessionId": 42, "data": "ZmFrZQ=="}})
        self.assertEqual(async_calls, [("Page.screencastFrameAck", {"sessionId": 42}, "cdp-1")])
        self.assertNotIn("Page.screencastFrameAck", sync_calls)


if __name__ == "__main__":
    unittest.main()
