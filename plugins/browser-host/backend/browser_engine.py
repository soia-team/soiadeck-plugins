"""Managed Chromium engine core: pipe CDP, Context/Tab leases, and runtime guards."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import signal
import threading
import time
from typing import Any

from .cdp_pipe import CdpPipeClient, sanitize_child_env
from .chromium_discovery import DiscoveredRuntime, discover_compatible_chromium
from .errors import BrowserEngineError
from .filtering_proxy import DialIpFn, LocalFilteringProxy
from .process_ledger import BrowserProcessLedger
from .security_policy import (
    DOWNLOAD_MAX_AGE_S,
    DOWNLOAD_MAX_TOTAL_BYTES,
    HostResolver,
    UrlSecurityPolicy,
    cleanup_session_download_dir,
    ensure_isolated_download_dir,
    reconcile_download_dirs,
    sanitize_download_filename,
)
from .takeover_state import sanitize_debug_text, sanitize_url

MAX_TABS_PER_SESSION = 3
DEFAULT_IDLE_TIMEOUT_S = 120.0
DEFAULT_SESSION_IDLE_TIMEOUT_S = 1800.0
MAX_CONSOLE_BUFFER = 200
MAX_NETWORK_BUFFER = 200
MAX_NETWORK_INFLIGHT = 500


def build_chromium_launch_args(
    *,
    profile_dir: Path,
    headless: bool = True,
    proxy_port: int | None = None,
    proxy_host: str = "127.0.0.1",
    proxy_mode: str = "direct",
) -> list[str]:
    """Build hardened Chromium CLI flags enforcing --remote-debugging-pipe and filtering proxy."""
    del proxy_mode
    args = [
        "--remote-debugging-pipe",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        # Isolated plugin HOME lacks login keychain; prevent macOS Keychain prompt/hang during navigation.
        "--use-mock-keychain",
        "--password-store=basic",
        "--disable-background-networking",
        "--disable-default-apps",
        "--disable-sync",
        "--disable-extensions",
        "--disable-component-update",
        "--disable-quic",
        "--disable-features=Translate,OptimizationHints,AsyncDns,DnsOverHttps,PreconnectToSearch,NetworkPrediction",
        "--proxy-bypass-list=<-loopback>",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--enforce-webrtc-ip-permission-check",
    ]
    if headless:
        args.append("--headless=new")
    if proxy_port is not None and proxy_port > 0:
        args.append(f"--proxy-server={proxy_host}:{int(proxy_port)}")
    return args


def _seed_isolated_profile_preferences(profile_dir: Path) -> None:
    """Create isolated 0700 profile directory with DNS prefetch/prediction and non-proxied UDP off."""
    profile_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(profile_dir, 0o700)
    default_dir = profile_dir / "Default"
    default_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(default_dir, 0o700)
    prefs = {
        "webrtc": {
            "ip_handling_policy": "disable_non_proxied_udp",
            "multiple_routes_enabled": False,
            "nonproxied_udp_enabled": False,
        },
        "dns_prefetching": {
            "enabled": False,
        },
        "net": {
            "network_prediction_options": 2,
        },
    }
    prefs_path = default_dir / "Preferences"
    if prefs_path.exists():
        try:
            existing = json.loads(prefs_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            existing = {}
        if isinstance(existing, dict):
            existing.update(prefs)
            prefs = existing
    prefs_path.write_text(json.dumps(prefs, separators=(",", ":")), encoding="utf-8")
    os.chmod(prefs_path, 0o600)


@dataclass
class _SessionState:
    chat_session_id: str
    browser_context_id: str
    owner_mode: str
    tab_ids: list[str] = field(default_factory=list)
    active_tab_id: str | None = None


@dataclass
class _TabState:
    tab_id: str
    chat_session_id: str
    target_id: str
    cdp_session_id: str
    browser_context_id: str
    owner_mode: str
    lock: threading.Lock = field(default_factory=threading.Lock)
    current_url: str = "about:blank"
    top_level_url: str = "about:blank"
    pending_document_url: str | None = None
    last_security_error: BrowserEngineError | None = None
    last_blocked_reason: str | None = None
    last_download: dict[str, Any] | None = None
    security_events: list[dict[str, Any]] = field(default_factory=list)
    console_messages: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=MAX_CONSOLE_BUFFER))
    network_requests: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=MAX_NETWORK_BUFFER))
    network_inflight: dict[str, dict[str, Any]] = field(default_factory=dict)


class BrowserEngine:
    """Manages one Chromium process over FD 3/4 pipe with strict isolation and SSRF checks."""

    def __init__(
        self,
        *,
        data_root: Path,
        configured_executable: str | None = None,
        proxy_mode: str = "direct",
        headless: bool = True,
        protected_ports: tuple[int, ...] = (),
        resolver: HostResolver | None = None,
        search_paths: tuple[str, ...] | None = None,
        env_path: str | None = None,
        save_dialog_handler: Any = None,
        dial_validated_ip: DialIpFn | None = None,
        idle_timeout_s: float = DEFAULT_IDLE_TIMEOUT_S,
        session_idle_timeout_s: float = DEFAULT_SESSION_IDLE_TIMEOUT_S,
    ) -> None:
        self._data_root = data_root.resolve()
        self._configured_executable = configured_executable
        self._proxy_mode = proxy_mode if proxy_mode in ("direct", "system") else "direct"
        self._headless = headless
        self._search_paths = search_paths
        self._env_path = env_path
        self._save_dialog_handler = save_dialog_handler
        self._idle_timeout_s = max(0.05, float(idle_timeout_s))
        self._session_idle_timeout_s = max(self._idle_timeout_s, float(session_idle_timeout_s))
        self._last_activity_at = time.monotonic()
        self._active_browser_pid: int | None = None
        self._ledger = BrowserProcessLedger(self._data_root)
        self._policy = UrlSecurityPolicy(protected_ports=protected_ports, resolver=resolver)
        self._lock = threading.RLock()
        self._start_lock = threading.Lock()
        self._open_tab_lock = threading.RLock()
        self._safe_logs: list[str] = []
        self._proxy = LocalFilteringProxy(
            policy=self._policy,
            dial_validated_ip=dial_validated_ip,
            on_event=self._log_event,
        )
        self._runtime: DiscoveredRuntime | None = None
        self._client: CdpPipeClient | None = None
        self._degraded_error: BrowserEngineError | None = None
        self._sessions: dict[str, _SessionState] = {}
        self._tabs: dict[str, _TabState] = {}
        self._tabs_by_cdp_sid: dict[str, _TabState] = {}
        self._request_urls: dict[str, tuple[str, str, str]] = {}
        self._cdp_listeners: dict[int, Callable[[str, dict[str, Any], str | None], None]] = {}
        self._next_listener_id = 1

    @property
    def proxy(self) -> LocalFilteringProxy:
        """Return the in-process filtering proxy instance."""
        return self._proxy

    def _log_event(self, event: str, **fields: Any) -> None:
        pairs = " ".join(f"{k}={v}" for k, v in sorted(fields.items()) if v is not None)
        line = f"{event} {pairs}".strip()
        with self._lock:
            self._safe_logs.append(line)
            if len(self._safe_logs) > 200:
                del self._safe_logs[:-200]

    @property
    def logs(self) -> list[str]:
        """Return redacted English diagnostic log lines."""
        with self._lock:
            return list(self._safe_logs)

    @property
    def policy(self) -> UrlSecurityPolicy:
        """Return the underlying SSRF and loopback exemption policy."""
        return self._policy

    def touch_activity(self) -> None:
        """Record real browser usage so idle reaping waits a full idle window."""
        with self._lock:
            self._last_activity_at = time.monotonic()

    def is_running(self) -> bool:
        """Return True while the managed Chromium pipe process is alive."""
        with self._lock:
            return self._client is not None and self._client.returncode is None

    def has_active_sessions(self) -> bool:
        """Return True while any browser tab is still open."""
        with self._lock:
            return bool(self._tabs) or any(bool(sess.tab_ids) for sess in self._sessions.values())

    def cleanup_stale_processes(self) -> int:
        """Clean up verified stale browser processes from an earlier run using the ledger."""
        return self._ledger.cleanup_stale_browser_processes()

    def force_kill_browser_group_nowait(self) -> None:
        """Send SIGKILL to the tracked browser process group without acquiring any engine lock."""
        pid = self._active_browser_pid
        if isinstance(pid, int) and pid > 1:
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass

    def reap_if_idle(
        self,
        *,
        now: float | None = None,
        busy_check: Callable[[], bool] | None = None,
        viewer_or_takeover_busy: Callable[[], bool] | None = None,
    ) -> bool:
        """Atomically check idle state and stop Chromium under engine locks to prevent open_tab races.

        Reaps after ``idle_timeout_s`` when no tabs remain, or closes lingering tabs and reaps after
        ``session_idle_timeout_s`` when completely idle with no viewer and no human takeover.
        """
        if not self._open_tab_lock.acquire(blocking=False):
            return False
        try:
            with self._lock:
                if self._client is None:
                    return False
                current = time.monotonic() if now is None else float(now)
                dead_already = self._client.returncode is not None
                if not dead_already:
                    guard = viewer_or_takeover_busy or busy_check
                    if guard is not None and guard():
                        return False
                    idle_for = current - self._last_activity_at
                    if self.has_active_sessions():
                        if idle_for < self._session_idle_timeout_s:
                            return False
                    elif idle_for < self._idle_timeout_s:
                        return False
                # Keep holding _open_tab_lock and _lock through stop() so a concurrent open_tab waits cleanly.
                self.stop()
                self._log_event("browser_engine_idle_stopped")
                return True
        finally:
            self._open_tab_lock.release()

    def add_protected_ports(self, ports: tuple[int, ...] | list[int]) -> None:
        """Dynamically add host daemon or sibling plugin ports to the permanent deny list."""
        self._policy.add_protected_ports(ports)

    def grant_localhost_exemption(
        self,
        session_id: str,
        *,
        url: str | None = None,
        host: str | None = None,
        port: int | None = None,
        extra_protected_ports: tuple[int, ...] | list[int] = (),
    ) -> tuple[str, int, str]:
        """Grant a strict ``(session_id, loopback_host, port)`` exemption."""
        runtime_ports = [self._proxy.port] if self._proxy.port > 0 else []
        merged = list(extra_protected_ports) + runtime_ports
        canon_host, resolved_port, origin = self._policy.grant_localhost_exemption(
            session_id,
            raw_url=url,
            host=host,
            port=port,
            extra_protected_ports=merged,
        )
        self._log_event("localhost_exemption_granted", session=session_id, host=canon_host, port=resolved_port)
        return canon_host, resolved_port, origin

    def revoke_localhost_exemption(
        self,
        session_id: str,
        *,
        url: str | None = None,
        host: str | None = None,
        port: int | None = None,
    ) -> bool:
        """Revoke one single-port exemption for ``session_id``."""
        removed = self._policy.revoke_localhost_exemption(session_id, raw_url=url, host=host, port=port)
        if removed:
            self._log_event("localhost_exemption_revoked", session=session_id)
        return removed

    def revoke_session_exemptions(self, session_id: str) -> int:
        """Revoke all single-port exemptions associated with ``session_id``."""
        count = self._policy.revoke_session_exemptions(session_id)
        if count > 0:
            self._log_event("localhost_session_exemptions_cleared", session=session_id, count=count)
        return count

    def is_exemptable_url(self, raw_url: str | None) -> bool:
        """Return True iff ``raw_url`` targets a non-protected HTTP loopback origin."""
        if not raw_url:
            return False
        runtime_ports = [self._proxy.port] if self._proxy.port > 0 else []
        return self._policy.is_exemptable_target(raw_url, extra_protected_ports=runtime_ports)

    @property
    def launch_args(self) -> list[str]:
        """Return profile-isolated hardened Chromium CLI arguments."""
        proxy_port = self._proxy.start()
        self._policy.add_protected_ports([proxy_port])
        profile_dir = self._data_root / "profiles" / "engine-default"
        _seed_isolated_profile_preferences(profile_dir)
        return build_chromium_launch_args(
            profile_dir=profile_dir,
            headless=self._headless,
            proxy_port=proxy_port,
            proxy_host=self._proxy.host,
        )

    def health_status(self) -> dict[str, Any]:
        """Return read-only runtime health status without triggering downloads."""
        with self._lock:
            proxy_port = self._proxy.port or None
            if self._degraded_error is not None:
                return {
                    "state": "degraded",
                    "error": self._degraded_error.to_payload()["error"],
                    "pipe_transport": True,
                    "tcp_debug_port": None,
                    "proxy_port": proxy_port,
                }
            if self._client is not None and self._runtime is not None:
                return {
                    "state": "ready",
                    "runtime_version": self._runtime.version,
                    "source": self._runtime.source,
                    "pipe_transport": True,
                    "tcp_debug_port": None,
                    "proxy_port": proxy_port,
                    "active_sessions": len(self._sessions),
                    "active_tabs": len(self._tabs),
                }
            return {
                "state": "idle",
                "pipe_transport": True,
                "tcp_debug_port": None,
                "proxy_port": proxy_port,
            }

    def start(self) -> DiscoveredRuntime:
        """Probe Chromium read-only and boot the --remote-debugging-pipe transport outside self._lock."""
        with self._lock:
            if self._client is not None and self._runtime is not None and self._client.returncode is None:
                self._last_activity_at = time.monotonic()
                return self._runtime
        with self._start_lock:
            stale_client: CdpPipeClient | None = None
            stale_pid: int | None = None
            with self._lock:
                if self._client is not None and self._runtime is not None and self._client.returncode is None:
                    self._last_activity_at = time.monotonic()
                    return self._runtime
                if self._client is not None:
                    stale_client = self._client
                    stale_pid = stale_client.pid
                    self._client = None
                    self._runtime = None
                configured_executable = self._configured_executable
                search_paths = self._search_paths
                env_path = self._env_path
                headless = self._headless
            if stale_client is not None:
                stale_client.close()
                if stale_pid is not None:
                    self._ledger.clear_browser_process(pid=stale_pid)
            self._ledger.cleanup_stale_browser_processes()
            try:
                runtime = discover_compatible_chromium(
                    configured_path=configured_executable,
                    search_paths=search_paths,
                    env_path=env_path,
                    probe_pipe=True,
                )
            except BrowserEngineError as exc:
                with self._lock:
                    self._degraded_error = exc
                self._log_event("browser_runtime_unavailable", code=exc.code)
                raise

            proxy_port = self._proxy.start()
            self._policy.add_protected_ports([proxy_port])
            profile_dir = self._data_root / "profiles" / "default"
            _seed_isolated_profile_preferences(profile_dir)
            cmd = [runtime.executable_path] + build_chromium_launch_args(
                profile_dir=profile_dir,
                headless=headless,
                proxy_port=proxy_port,
                proxy_host=self._proxy.host,
            ) + ["about:blank"]
            client = CdpPipeClient(
                cmd,
                env=sanitize_child_env(allow_proxy_env=False),
                allow_proxy_env=False,
                on_event=self._handle_cdp_event,
            )
            client.start()
            spawned_pid = client.pid
            with self._lock:
                self._active_browser_pid = spawned_pid
            if spawned_pid is not None:
                self._ledger.record_browser_process(spawned_pid, cmd)
            try:
                client.call("Browser.getVersion", timeout=5.0)
            except BrowserEngineError as exc:
                client.close()
                with self._lock:
                    if self._active_browser_pid == spawned_pid:
                        self._active_browser_pid = None
                if spawned_pid is not None:
                    self._ledger.clear_browser_process(pid=spawned_pid)
                self._proxy.stop()
                wrapped = (
                    exc
                    if exc.code == "browser.runtime_incompatible"
                    else BrowserEngineError(
                        "browser.runtime_incompatible",
                        "Chromium pipe handshake failed after spawn.",
                        details={"reason": "pipe_handshake_failed"},
                    )
                )
                with self._lock:
                    self._degraded_error = wrapped
                self._log_event("browser_pipe_start_failed", code=wrapped.code)
                raise wrapped from exc
            with self._lock:
                self._runtime = runtime
                self._client = client
                self._degraded_error = None
                self._last_activity_at = time.monotonic()
            self._log_event("browser_engine_started", source=runtime.source, proxy_port=proxy_port)
            return runtime

    def open_tab(
        self,
        chat_session_id: str,
        *,
        url: str = "about:blank",
        owner_mode: str = "agent",
    ) -> _TabState:
        """Create/reuse an isolated session BrowserContext and allocate a leased Tab."""
        if url != "about:blank":
            self._policy.validate_url_target(
                url,
                resource_type="Document",
                method="GET",
                session_id=chat_session_id,
            )
        # Hold _open_tab_lock across start() so reap_if_idle cannot stop the browser before tab creation.
        with self._open_tab_lock:
            self.start()
            with self._lock:
                client = self._client
                sess = self._sessions.get(chat_session_id)
            assert client is not None
            if sess is None:
                ctx_res = client.call(
                    "Target.createBrowserContext",
                    {"disposeOnDetach": True},
                )
                ctx_id = str(ctx_res.get("browserContextId") or "")
                if not ctx_id:
                    raise BrowserEngineError("internal_error", "Failed to create isolated BrowserContext.")
                with self._lock:
                    sess = self._sessions.get(chat_session_id)
                    if sess is None:
                        sess = _SessionState(
                            chat_session_id=chat_session_id,
                            browser_context_id=ctx_id,
                            owner_mode=owner_mode,
                        )
                        self._sessions[chat_session_id] = sess
            with self._lock:
                if len(sess.tab_ids) >= MAX_TABS_PER_SESSION:
                    raise BrowserEngineError(
                        "page_limit",
                        "Maximum open tabs reached for this session.",
                        details={"limit": MAX_TABS_PER_SESSION},
                    )
                ctx_id = sess.browser_context_id

            target_res = client.call(
                "Target.createTarget",
                {"url": "about:blank", "browserContextId": ctx_id},
            )
            target_id = str(target_res.get("targetId") or "")
            attach_res = client.call(
                "Target.attachToTarget",
                {"targetId": target_id, "flatten": True},
            )
            cdp_sid = str(attach_res.get("sessionId") or "")
            with self._lock:
                tab_id = f"tab-{len(self._tabs) + 1}-{target_id}"
                tab = _TabState(
                    tab_id=tab_id,
                    chat_session_id=chat_session_id,
                    target_id=target_id,
                    cdp_session_id=cdp_sid,
                    browser_context_id=ctx_id,
                    owner_mode=owner_mode,
                )
                sess.tab_ids.append(tab_id)
                sess.active_tab_id = tab_id
                self._tabs[tab_id] = tab
                self._tabs_by_cdp_sid[cdp_sid] = tab

        self._configure_tab_security(tab)
        if url != "about:blank":
            self.navigate(tab.tab_id, url)
        return tab

    def _configure_tab_security(self, tab: _TabState) -> None:
        assert self._client is not None
        sid = tab.cdp_session_id
        dl_dir = ensure_isolated_download_dir(self._data_root, tab.chat_session_id)
        self._client.call("Page.enable", session_id=sid)
        self._client.call("Network.enable", session_id=sid)
        self._client.call("Security.enable", session_id=sid)
        for domain in ("Runtime.enable", "Log.enable"):
            try:
                self._client.call(domain, session_id=sid)
            except BrowserEngineError:
                pass
        self._client.call("Security.setIgnoreCertificateErrors", {"ignore": False}, session_id=sid)
        self._client.call("Page.setInterceptFileChooserDialog", {"enabled": True}, session_id=sid)
        self._client.call(
            "Browser.setDownloadBehavior",
            {
                "behavior": "allowAndName",
                "downloadPath": str(dl_dir),
                "browserContextId": tab.browser_context_id,
                "eventsEnabled": True,
            },
        )
        for perm_name in ("clipboardReadWrite", "clipboardSanitizedWrite", "geolocation", "notifications"):
            try:
                self._client.call(
                    "Browser.setPermission",
                    {
                        "permission": {"name": perm_name},
                        "setting": "denied",
                        "browserContextId": tab.browser_context_id,
                    },
                )
            except BrowserEngineError:
                pass
        self._client.call(
            "Fetch.enable",
            {
                "patterns": [
                    {"urlPattern": "*", "requestStage": "Request"},
                    {"urlPattern": "*", "requestStage": "Response"},
                ],
                "handleAuthRequests": True,
            },
            session_id=sid,
        )

    def _get_tab(self, tab_id: str) -> _TabState:
        with self._lock:
            tab = self._tabs.get(tab_id)
        if tab is None:
            raise BrowserEngineError("page_not_found", "Tab does not exist or is already closed.", details={"page_id": tab_id})
        return tab

    def add_cdp_event_listener(
        self,
        callback: Callable[[str, dict[str, Any], str | None], None],
    ) -> Callable[[], None]:
        """Register a listener for raw CDP events and return an unsubscribe callback."""
        with self._lock:
            lid = self._next_listener_id
            self._next_listener_id += 1
            self._cdp_listeners[lid] = callback

        def _unsubscribe() -> None:
            with self._lock:
                self._cdp_listeners.pop(lid, None)

        return _unsubscribe

    def active_tab_for_session(self, chat_session_id: str) -> _TabState | None:
        """Return the selected or latest open tab for ``chat_session_id`` if one exists."""
        with self._lock:
            sess = self._sessions.get(chat_session_id)
            if sess is None or not sess.tab_ids:
                return None
            if sess.active_tab_id and sess.active_tab_id in sess.tab_ids and sess.active_tab_id in self._tabs:
                return self._tabs[sess.active_tab_id]
            for tid in reversed(sess.tab_ids):
                tab = self._tabs.get(tid)
                if tab is not None:
                    sess.active_tab_id = tid
                    return tab
            return None

    def select_tab(self, chat_session_id: str, tab_id: str) -> _TabState:
        """Switch the active tab for ``chat_session_id`` after verifying ownership."""
        self.touch_activity()
        with self._lock:
            sess = self._sessions.get(chat_session_id)
            tab = self._tabs.get(tab_id)
            if sess is None or tab is None or tab.chat_session_id != chat_session_id or tab_id not in sess.tab_ids:
                raise BrowserEngineError(
                    "page_not_found",
                    "Tab does not exist for this session.",
                    details={"page_id": tab_id},
                )
            sess.active_tab_id = tab_id
            client = self._client
        if client is not None:
            try:
                client.call("Target.activateTarget", {"targetId": tab.target_id}, timeout=3.0)
            except BrowserEngineError:
                pass
        return tab

    def get_console_messages(
        self,
        chat_session_id: str,
        tab_id: str,
        *,
        level: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Return bounded, redacted console messages collected for a session tab."""
        clamped = max(1, min(int(limit), MAX_CONSOLE_BUFFER))
        norm_level = (level or "").strip().lower()
        if norm_level == "warn":
            norm_level = "warning"
        with self._lock:
            tab = self._tabs.get(tab_id)
            if tab is None or tab.chat_session_id != chat_session_id:
                raise BrowserEngineError(
                    "page_not_found",
                    "Tab does not exist for this session.",
                    details={"page_id": tab_id},
                )
            items = list(tab.console_messages)
        if norm_level and norm_level != "all":
            items = [item for item in items if item.get("level") == norm_level]
        return [dict(item) for item in items[-clamped:]]

    def get_network_requests(
        self,
        chat_session_id: str,
        tab_id: str,
        *,
        limit: int = 50,
        resource_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return bounded network request summaries without headers, cookies, or bodies."""
        clamped = max(1, min(int(limit), MAX_NETWORK_BUFFER))
        norm_type = (resource_type or "").strip().lower()
        with self._lock:
            tab = self._tabs.get(tab_id)
            if tab is None or tab.chat_session_id != chat_session_id:
                raise BrowserEngineError(
                    "page_not_found",
                    "Tab does not exist for this session.",
                    details={"page_id": tab_id},
                )
            items = list(tab.network_requests)
        if norm_type and norm_type != "all":
            items = [item for item in items if str(item.get("resource_type", "")).lower() == norm_type]
        return [dict(item) for item in items[-clamped:]]

    def session_tabs(self, chat_session_id: str) -> list[_TabState]:
        """Return ordered open tabs belonging to ``chat_session_id``."""
        with self._lock:
            sess = self._sessions.get(chat_session_id)
            if sess is None:
                return []
            return [self._tabs[tid] for tid in sess.tab_ids if tid in self._tabs]

    def ensure_session_tab(
        self,
        chat_session_id: str,
        *,
        owner_mode: str = "agent",
    ) -> _TabState:
        """Return the active tab for ``chat_session_id``, opening one if none exists."""
        existing = self.active_tab_for_session(chat_session_id)
        if existing is not None:
            return existing
        return self.open_tab(chat_session_id, url="about:blank", owner_mode=owner_mode)

    def call_cdp(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        cdp_session_id: str | None = None,
        timeout: float = 10.0,
    ) -> dict[str, Any]:
        """Ensure runtime started and invoke one CDP JSON-RPC command over pipe."""
        self.start()
        self.touch_activity()
        with self._lock:
            client = self._client
        if client is None:
            raise BrowserEngineError("browser.runtime_incompatible", "CDP pipe client is not available.")
        return client.call(method, params, session_id=cdp_session_id, timeout=timeout)

    def send_cdp_async(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        cdp_session_id: str | None = None,
    ) -> None:
        """Send a fire-and-forget CDP command without blocking the reader thread."""
        with self._lock:
            client = self._client
        if client is None:
            return
        client.send_async(method, params, session_id=cdp_session_id)

    def validate_navigation_url(self, url: str, *, session_id: str | None = None) -> tuple[str, int, list[str]]:
        """Validate a document navigation URL against SSRF policy and session exemptions."""
        return self._policy.validate_url_target(
            url,
            resource_type="Document",
            method="GET",
            session_id=session_id,
        )

    def apply_runtime_config(
        self,
        *,
        configured_executable: str | None = None,
        proxy_mode: str | None = None,
    ) -> dict[str, Any]:
        """Apply updated settings safely; runtime executable changes take effect immediately when idle."""
        restart_needed = False
        with self._lock:
            if proxy_mode in ("direct", "system"):
                self._proxy_mode = proxy_mode
            if configured_executable is not None:
                cleaned = configured_executable.strip() or None
                if cleaned != self._configured_executable:
                    self._configured_executable = cleaned
                    if self._client is not None:
                        if not self._sessions:
                            restart_needed = True
                        else:
                            self._log_event("config_executable_pending_restart")
        if restart_needed:
            self.stop()
            try:
                self.start()
            except BrowserEngineError:
                pass
        return {
            "proxy_mode": self._proxy_mode,
            "configured_executable_set": bool(self._configured_executable),
        }

    def navigate(self, tab_id: str, url: str) -> dict[str, Any]:
        """Acquire exclusive tab lock, pre-validate target URL, and navigate via CDP."""
        tab = self._get_tab(tab_id)
        if not tab.lock.acquire(blocking=False):
            raise BrowserEngineError("busy", "Another operation is active on this tab.", retryable=True)
        try:
            assert self._client is not None
            tab.last_security_error = None
            tab.last_blocked_reason = None
            host, port, _ips = self._policy.validate_url_target(
                url,
                resource_type="Document",
                method="GET",
                session_id=tab.chat_session_id,
            )
            tab.pending_document_url = url
            res = self._client.call("Page.navigate", {"url": url}, session_id=tab.cdp_session_id)
            if tab.last_security_error is not None:
                raise tab.last_security_error
            if res.get("errorText"):
                err_text = str(res["errorText"])
                code = "cert_error" if "CERT" in err_text.upper() else "navigation_failed"
                raise BrowserEngineError(code, "Navigation failed.", retryable=(code == "navigation_failed"), details={"net_error": err_text, "host": host})
            tab.current_url = url
            tab.top_level_url = url
            self._log_event("tab_navigated", host=host, port=port)
            return {"page_id": tab.tab_id, "host": host, "status": "loaded"}
        finally:
            tab.pending_document_url = None
            tab.lock.release()

    def close_tab(self, tab_id: str) -> None:
        """Close one leased tab and revoke its session exemptions when no tabs remain."""
        self.touch_activity()
        revoke_sid: str | None = None
        with self._lock:
            tab = self._tabs.pop(tab_id, None)
            if tab is None:
                return
            tab.console_messages.clear()
            tab.network_requests.clear()
            tab.network_inflight.clear()
            self._tabs_by_cdp_sid.pop(tab.cdp_session_id, None)
            sess = self._sessions.get(tab.chat_session_id)
            if sess is not None and tab_id in sess.tab_ids:
                sess.tab_ids.remove(tab_id)
                if sess.active_tab_id == tab_id:
                    sess.active_tab_id = sess.tab_ids[-1] if sess.tab_ids else None
                if not sess.tab_ids:
                    revoke_sid = tab.chat_session_id
        if revoke_sid is not None:
            self.revoke_session_exemptions(revoke_sid)
        if self._client is not None:
            try:
                self._client.call("Target.closeTarget", {"targetId": tab.target_id})
            except BrowserEngineError:
                pass

    def reconcile_downloads(
        self,
        *,
        max_age_s: float = DOWNLOAD_MAX_AGE_S,
        max_total_bytes: int = DOWNLOAD_MAX_TOTAL_BYTES,
    ) -> dict[str, int]:
        """Enforce TTL and total disk quota on per-session download staging directories."""
        with self._lock:
            active_sids = tuple(self._sessions.keys())
        return reconcile_download_dirs(
            self._data_root,
            active_session_ids=active_sids,
            max_age_s=max_age_s,
            max_total_bytes=max_total_bytes,
        )

    def close_session(self, chat_session_id: str) -> None:
        """Dispose one conversation's BrowserContext, tabs, downloads, and localhost exemptions."""
        self.touch_activity()
        with self._lock:
            sess = self._sessions.pop(chat_session_id, None)
        if sess is not None:
            for tab_id in list(sess.tab_ids):
                self.close_tab(tab_id)
            if self._client is not None:
                try:
                    self._client.call("Target.disposeBrowserContext", {"browserContextId": sess.browser_context_id})
                except BrowserEngineError:
                    pass
        self.revoke_session_exemptions(chat_session_id)
        self._proxy.revoke_session_credentials(chat_session_id)
        cleanup_session_download_dir(self._data_root, chat_session_id)

    def _handle_cdp_event(self, method: str, params: dict[str, Any], cdp_sid: str | None) -> None:
        with self._lock:
            tab = self._tabs_by_cdp_sid.get(cdp_sid) if cdp_sid else None
            listeners = list(self._cdp_listeners.values())
            client = self._client
        if tab is not None and client is not None:
            if method == "Fetch.requestPaused":
                self._on_fetch_paused(tab, params)
            elif method == "Fetch.authRequired":
                self._on_fetch_auth_required(tab, params)
            elif method == "Network.requestWillBeSent":
                self._on_network_request_will_be_sent(tab, params)
            elif method == "Network.responseReceived":
                self._on_network_response(tab, params)
            elif method == "Network.loadingFinished":
                req_id = str(params.get("requestId") or "")
                if req_id:
                    with self._lock:
                        tab.network_inflight.pop(req_id, None)
            elif method == "Runtime.consoleAPICalled":
                self._on_console_api_called(tab, params)
            elif method == "Runtime.exceptionThrown":
                self._on_runtime_exception(tab, params)
            elif method == "Log.entryAdded":
                self._on_log_entry_added(tab, params)
            elif method == "Page.frameNavigated":
                frame = params.get("frame")
                if isinstance(frame, dict) and not frame.get("parentId"):
                    frame_url = frame.get("url")
                    if isinstance(frame_url, str) and frame_url:
                        tab.top_level_url = frame_url
                        tab.current_url = frame_url
            elif method == "Network.loadingFailed":
                self._on_network_loading_failed(tab, params)
                err_text = str(params.get("errorText") or "")
                if "CERT" in err_text.upper():
                    tab.last_security_error = BrowserEngineError(
                        "cert_error",
                        "Certificate validation failed; bypass is forbidden.",
                        details={"net_error": err_text},
                    )
                    self._log_event("cert_error", error=err_text)
            elif method == "Page.fileChooserOpened":
                if tab.owner_mode == "agent":
                    tab.last_security_error = BrowserEngineError(
                        "upload_forbidden",
                        "File upload dialogs are blocked in agent mode.",
                    )
                    client.send_async("Page.handleFileChooser", {"action": "cancel"}, session_id=tab.cdp_session_id)
                    self._log_event("agent_upload_blocked")
            elif method == "Browser.downloadWillBegin":
                suggested = str(params.get("suggestedFilename") or "download.bin")
                try:
                    safe_name = sanitize_download_filename(suggested, mode=tab.owner_mode)
                    staged_path = ensure_isolated_download_dir(self._data_root, tab.chat_session_id) / safe_name
                    if tab.owner_mode != "agent" and callable(self._save_dialog_handler):
                        chosen = self._save_dialog_handler(safe_name, staged_path)
                        if chosen is None:
                            guid = params.get("guid")
                            if isinstance(guid, str) and guid:
                                client.send_async(
                                    "Browser.cancelDownload",
                                    {"guid": guid, "browserContextId": tab.browser_context_id},
                                )
                            staged_path.unlink(missing_ok=True)
                            tab.last_download = {"cancelled": True, "filename_sanitized": safe_name}
                            return
                    tab.last_download = {"filename_sanitized": safe_name, "staged": True}
                except BrowserEngineError as exc:
                    tab.last_security_error = exc
                    tab.security_events.append({"kind": exc.code, **exc.details})
                    guid = params.get("guid")
                    if isinstance(guid, str) and guid:
                        client.send_async(
                            "Browser.cancelDownload",
                            {"guid": guid, "browserContextId": tab.browser_context_id},
                        )
                    self._log_event("download_blocked", code=exc.code, ext=exc.details.get("ext"))
        for cb in listeners:
            try:
                cb(method, params, cdp_sid)
            except Exception:  # noqa: BLE001 - isolate subscriber callback errors from CDP loop
                pass

    def _on_fetch_paused(self, tab: _TabState, params: dict[str, Any]) -> None:
        assert self._client is not None
        request_id = str(params.get("requestId") or "")
        req = params.get("request") if isinstance(params.get("request"), dict) else {}
        req_url = str(req.get("url") or "")
        req_method = str(req.get("method") or "GET").upper()
        resource_type = str(params.get("resourceType") or "Other")
        status_code = params.get("responseStatusCode")
        if request_id and req_url:
            self._request_urls[request_id] = (req_url, resource_type, req_method)

        req_headers = req.get("headers") if isinstance(req.get("headers"), dict) else {}
        referer_hdr: str | None = None
        origin_hdr: str | None = None
        for hk, hv in req_headers.items():
            low = str(hk).lower()
            if low == "referer" and isinstance(hv, str):
                referer_hdr = hv
            elif low == "origin" and isinstance(hv, str):
                origin_hdr = hv
        is_explicit_doc_nav = resource_type == "Document" and tab.pending_document_url == req_url
        if is_explicit_doc_nav:
            referer_hdr = None
            origin_hdr = None

        try:
            if isinstance(status_code, int) and status_code in (301, 302, 303, 307, 308):
                headers = params.get("responseHeaders") or []
                location = ""
                for hdr in headers:
                    if isinstance(hdr, dict) and str(hdr.get("name") or "").lower() == "location":
                        location = str(hdr.get("value") or "")
                        break
                self._policy.check_redirect_hop(
                    req_url,
                    location,
                    resource_type=resource_type,
                    method=req_method,
                    session_id=tab.chat_session_id,
                    top_level_url=tab.top_level_url,
                )
            else:
                self._policy.validate_url_target(
                    req_url,
                    resource_type=resource_type,
                    method=req_method,
                    session_id=tab.chat_session_id,
                    top_level_url=tab.top_level_url,
                    referer_url=referer_hdr,
                    origin_url=origin_hdr,
                    require_same_top_origin=not is_explicit_doc_nav,
                )
        except BrowserEngineError as exc:
            tab.last_security_error = exc
            tab.last_blocked_reason = str(exc.details.get("reason") or exc.code)
            tab.security_events.append({"kind": exc.code, **exc.details})
            self._log_event("fetch_blocked", code=exc.code, reason=tab.last_blocked_reason, method=req_method)
            self._client.send_async(
                "Fetch.failRequest",
                {"requestId": request_id, "errorReason": "BlockedByClient"},
                session_id=tab.cdp_session_id,
            )
            return

        if isinstance(status_code, int):
            self._client.send_async("Fetch.continueResponse", {"requestId": request_id}, session_id=tab.cdp_session_id)
        else:
            self._client.send_async("Fetch.continueRequest", {"requestId": request_id}, session_id=tab.cdp_session_id)

    def _normalize_console_level(self, raw_level: str) -> str:
        level = raw_level.strip().lower()
        if level in ("warn", "warning"):
            return "warning"
        if level in ("error", "assert"):
            return "error"
        if level in ("debug", "trace"):
            return "debug"
        if level == "info":
            return "info"
        return "log"

    def _on_console_api_called(self, tab: _TabState, params: dict[str, Any]) -> None:
        raw_type = str(params.get("type") or "log")
        raw_args = params.get("args") if isinstance(params.get("args"), list) else []
        parts: list[str] = []
        for arg in raw_args[:10]:
            if not isinstance(arg, dict):
                continue
            if "value" in arg and arg["value"] is not None:
                parts.append(str(arg["value"]))
            elif arg.get("description"):
                parts.append(str(arg["description"]))
            elif arg.get("type"):
                parts.append(f"[{arg['type']}]")
        text = sanitize_debug_text(" ".join(parts), limit=512)
        entry = {
            "level": self._normalize_console_level(raw_type),
            "text": text,
            "timestamp": params.get("timestamp"),
            "source": "console",
        }
        with self._lock:
            tab.console_messages.append(entry)

    def _on_runtime_exception(self, tab: _TabState, params: dict[str, Any]) -> None:
        details = params.get("exceptionDetails") if isinstance(params.get("exceptionDetails"), dict) else {}
        exc_obj = details.get("exception") if isinstance(details.get("exception"), dict) else {}
        raw_text = str(exc_obj.get("description") or details.get("text") or "Uncaught exception")
        entry = {
            "level": "error",
            "text": sanitize_debug_text(raw_text, limit=512),
            "timestamp": params.get("timestamp"),
            "source": "exception",
        }
        with self._lock:
            tab.console_messages.append(entry)

    def _on_log_entry_added(self, tab: _TabState, params: dict[str, Any]) -> None:
        raw_entry = params.get("entry") if isinstance(params.get("entry"), dict) else {}
        entry = {
            "level": self._normalize_console_level(str(raw_entry.get("level") or "log")),
            "text": sanitize_debug_text(str(raw_entry.get("text") or ""), limit=512),
            "timestamp": raw_entry.get("timestamp"),
            "source": sanitize_debug_text(str(raw_entry.get("source") or "browser"), limit=32),
        }
        with self._lock:
            tab.console_messages.append(entry)

    def _on_network_request_will_be_sent(self, tab: _TabState, params: dict[str, Any]) -> None:
        req_id = str(params.get("requestId") or "")
        req = params.get("request") if isinstance(params.get("request"), dict) else {}
        if not req_id:
            return
        # Never capture headers, cookies, Authorization values, or request bodies.
        rec = {
            "request_id": req_id[:80],
            "url": sanitize_url(str(req.get("url") or "")),
            "method": sanitize_debug_text(str(req.get("method") or "GET").upper(), limit=16),
            "resource_type": sanitize_debug_text(str(params.get("type") or "Other"), limit=32),
            "start_mono": time.monotonic(),
        }
        with self._lock:
            if len(tab.network_inflight) >= MAX_NETWORK_INFLIGHT and req_id not in tab.network_inflight:
                oldest_key = next(iter(tab.network_inflight))
                tab.network_inflight.pop(oldest_key, None)
            tab.network_inflight[req_id] = rec

    def _record_network_response_summary(self, tab: _TabState, params: dict[str, Any]) -> None:
        req_id = str(params.get("requestId") or "")
        resp = params.get("response") if isinstance(params.get("response"), dict) else {}
        if not req_id:
            return
        with self._lock:
            inflight = tab.network_inflight.pop(req_id, None)
        start_mono = inflight.get("start_mono") if inflight else None
        duration_ms = round(max(0.0, (time.monotonic() - float(start_mono)) * 1000.0), 1) if isinstance(start_mono, float) else None
        status_raw = resp.get("status", 0)
        status = int(status_raw) if isinstance(status_raw, (int, float)) and not isinstance(status_raw, bool) else 0
        summary = {
            "request_id": req_id[:80],
            "url": sanitize_url(str(resp.get("url") or (inflight.get("url") if inflight else ""))),
            "method": str(inflight.get("method") if inflight else "GET"),
            "status": status,
            "resource_type": sanitize_debug_text(
                str(params.get("type") or (inflight.get("resource_type") if inflight else "Other")),
                limit=32,
            ),
            "duration_ms": duration_ms,
            "failed": False,
        }
        with self._lock:
            tab.network_requests.append(summary)

    def _on_network_loading_failed(self, tab: _TabState, params: dict[str, Any]) -> None:
        req_id = str(params.get("requestId") or "")
        if not req_id:
            return
        with self._lock:
            inflight = tab.network_inflight.pop(req_id, None)
        start_mono = inflight.get("start_mono") if inflight else None
        duration_ms = round(max(0.0, (time.monotonic() - float(start_mono)) * 1000.0), 1) if isinstance(start_mono, float) else None
        err_text = sanitize_debug_text(str(params.get("errorText") or "loading_failed"), limit=160)
        summary = {
            "request_id": req_id[:80],
            "url": str(inflight.get("url") if inflight else ""),
            "method": str(inflight.get("method") if inflight else "GET"),
            "status": 0,
            "resource_type": sanitize_debug_text(
                str(params.get("type") or (inflight.get("resource_type") if inflight else "Other")),
                limit=32,
            ),
            "duration_ms": duration_ms,
            "failed": True,
            "error_text": err_text,
        }
        with self._lock:
            tab.network_requests.append(summary)

    def _on_network_response(self, tab: _TabState, params: dict[str, Any]) -> None:
        assert self._client is not None
        self._record_network_response_summary(tab, params)
        resp = params.get("response") if isinstance(params.get("response"), dict) else {}
        remote_ip = resp.get("remoteIPAddress")
        remote_port = resp.get("remotePort")
        if (
            self._proxy.port > 0
            and isinstance(remote_ip, str)
            and remote_ip in ("127.0.0.1", "::1")
            and remote_port == self._proxy.port
        ):
            # Chrome reports the local filtering proxy socket as remoteIPAddress for proxied HTTP loads;
            # upstream IP pinning and rebinding checks already ran inside LocalFilteringProxy.
            return
        try:
            self._policy.check_remote_endpoint(
                str(remote_ip) if remote_ip is not None else None,
                int(remote_port) if isinstance(remote_port, int) else None,
                session_id=tab.chat_session_id,
                top_level_url=tab.top_level_url,
            )
        except BrowserEngineError as exc:
            tab.last_security_error = exc
            tab.last_blocked_reason = "dns_rebinding_blocked"
            tab.security_events.append({"kind": "dns_rebinding_blocked", "code": exc.code})
            self._log_event("dns_rebinding_blocked", port=remote_port)
            self._client.send_async("Page.stopLoading", session_id=tab.cdp_session_id)

    def _on_fetch_auth_required(self, tab: _TabState, params: dict[str, Any]) -> None:
        assert self._client is not None
        request_id = str(params.get("requestId") or "")
        if not request_id:
            return
        challenge = params.get("authChallenge")
        challenge_dict = challenge if isinstance(challenge, dict) else {}
        source = str(challenge_dict.get("source") or "").lower()
        origin = str(challenge_dict.get("origin") or "").lower()
        proxy_port = self._proxy.port
        matches_proxy = (
            source == "proxy"
            and proxy_port > 0
            and (f"127.0.0.1:{proxy_port}" in origin or f"localhost:{proxy_port}" in origin)
        )
        if matches_proxy:
            username, password = self._proxy.credentials_for_session(tab.chat_session_id)
            auth_response = {
                "response": "ProvideCredentials",
                "username": username,
                "password": password,
            }
        else:
            auth_response = {"response": "CancelAuth" if source == "proxy" else "Default"}
        self._client.send_async(
            "Fetch.continueWithAuth",
            {"requestId": request_id, "authChallengeResponse": auth_response},
            session_id=tab.cdp_session_id,
        )

    def stop(self) -> None:
        """Dispose all sessions, shut down Chromium, and stop the local filtering proxy."""
        with self._lock:
            sids = list(self._sessions)
        for sid in sids:
            self.close_session(sid)
        with self._lock:
            client = self._client
            self._client = None
            self._runtime = None
            self._sessions.clear()
            self._tabs.clear()
            self._tabs_by_cdp_sid.clear()
            self._request_urls.clear()
        pid = client.pid if client is not None else None
        if client is not None:
            client.close()
        if pid is not None:
            if self._active_browser_pid == pid:
                self._active_browser_pid = None
            self._ledger.clear_browser_process(pid=pid)
        self._proxy.stop()
