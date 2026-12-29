"""Clear browsing history (0600, no query strings) and isolated profile login data."""

from __future__ import annotations

import json
import logging
import os
import shutil
import stat
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from .cdp_channel import CdpTransportPort
from .input_control import SessionRegistry

_LOG = logging.getLogger("browser_host.session.clear")

MAX_HISTORY_ENTRIES = 200
PAGE_TTL_MS = 30 * 24 * 3600 * 1000
_PROFILE_DATA_TARGETS = (
    "Cookies",
    "Cookies-journal",
    "Trust Tokens",
    "Trust Tokens-journal",
    "TransportSecurity",
    "Local Storage",
    "Session Storage",
    "IndexedDB",
    "Service Worker",
    "Cache",
    "Code Cache",
    "GPUCache",
    "SharedStorage",
    "Storage",
    "Network",
)
_PROFILE_SUBDIRS = ("", "Default", "Default/Network")


def strip_url_query_and_fragment(raw_url: str | None) -> str | None:
    """Strip userinfo, query string, and fragment before disk persistence."""
    if not isinstance(raw_url, str):
        return None
    cleaned = raw_url.strip()
    if not cleaned:
        return None
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{parts.port}" if parts.port else host
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", "", ""))


def _atomic_write_0600(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    encoded = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        view = memoryview(encoded)
        sent = 0
        while sent < len(encoded):
            n = os.write(fd, view[sent:])
            if n <= 0:
                raise OSError("short file write")
            sent += n
        os.fsync(fd)
    finally:
        os.close(fd)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _read_json_or_empty(path: Path, default_obj: dict[str, Any]) -> dict[str, Any]:
    if not path.is_file():
        return dict(default_obj)
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode):
            return dict(default_obj)
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else dict(default_obj)
    except (OSError, UnicodeDecodeError, ValueError):
        return dict(default_obj)


class BrowserHistoryStore:
    """Manage 0600 browser-history.json & browser-pages.json without storing queries."""

    def __init__(self, data_dir: Path) -> None:
        self._cfg_dir = data_dir / "config"
        self.history_path = self._cfg_dir / "browser-history.json"
        self.pages_path = self._cfg_dir / "browser-pages.json"

    def record_visit(self, raw_url: str, title: str = "", visited_at_ms: int | None = None) -> bool:
        safe_url = strip_url_query_and_fragment(raw_url)
        if not safe_url:
            return False
        now_ms = int(time.time() * 1000) if visited_at_ms is None else int(visited_at_ms)
        doc = _read_json_or_empty(
            self.history_path,
            {"schema": "soiadeck.browser-history/1", "version": 1, "entries": []},
        )
        entries = [
            e
            for e in (doc.get("entries") or [])
            if isinstance(e, dict) and e.get("url") != safe_url
        ]
        entries.insert(0, {"url": safe_url, "title": str(title or "")[:200], "visited_at": now_ms})
        _atomic_write_0600(
            self.history_path,
            {
                "schema": "soiadeck.browser-history/1",
                "version": 1,
                "entries": entries[:MAX_HISTORY_ENTRIES],
            },
        )
        return True

    def record_page_state(
        self,
        host_key: str,
        session_id: str,
        raw_url: str,
        title: str = "",
        last_active_ms: int | None = None,
    ) -> bool:
        safe_url = strip_url_query_and_fragment(raw_url)
        if not safe_url:
            return False
        now_ms = int(time.time() * 1000) if last_active_ms is None else int(last_active_ms)
        cutoff = now_ms - PAGE_TTL_MS
        doc = _read_json_or_empty(
            self.pages_path,
            {"schema": "soiadeck.browser-pages/1", "version": 1, "pages": []},
        )
        pages = [
            p
            for p in (doc.get("pages") or [])
            if isinstance(p, dict)
            and int(p.get("last_active_at") or 0) >= cutoff
            and not (p.get("host_key") == host_key and p.get("session_id") == session_id)
        ]
        pages.insert(
            0,
            {
                "host_key": str(host_key),
                "session_id": str(session_id),
                "url": safe_url,
                "title": str(title or "")[:200],
                "last_active_at": now_ms,
            },
        )
        _atomic_write_0600(
            self.pages_path,
            {"schema": "soiadeck.browser-pages/1", "version": 1, "pages": pages[:MAX_HISTORY_ENTRIES]},
        )
        return True

    def clear_all(self) -> None:
        _atomic_write_0600(
            self.history_path,
            {"schema": "soiadeck.browser-history/1", "version": 1, "entries": []},
        )
        _atomic_write_0600(
            self.pages_path,
            {"schema": "soiadeck.browser-pages/1", "version": 1, "pages": []},
        )


class BrowserDataCleaner:
    """Coordinate clearing browsing history vs isolated profile login data."""

    def __init__(
        self,
        transport: CdpTransportPort,
        registry: SessionRegistry,
        history_store: BrowserHistoryStore,
        profiles_root: Path,
        *,
        on_state_change: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self._cdp = transport
        self._registry = registry
        self._history = history_store
        self._profiles_root = profiles_root
        self._on_state_change = on_state_change

    def clear_history(self) -> tuple[int, dict[str, Any]]:
        self._history.clear_all()
        cleared_sessions = 0
        for st in self._registry.all_sessions():
            st.evicted_full_url = None
            st.can_go_back = False
            st.can_go_forward = False
            try:
                self._cdp.call(
                    "Page.resetNavigationHistory",
                    {},
                    cdp_session_id=st.cdp_session_id,
                    timeout_s=3.0,
                )
            except Exception as exc:  # noqa: BLE001 - best-effort if page not attached
                _LOG.debug("reset_nav_history_skipped session=%s error=%s", st.session_id, type(exc).__name__)
            if self._on_state_change is not None:
                self._on_state_change(st.session_id, st.to_state_event())
            cleared_sessions += 1
        _LOG.info("browser_history_cleared sessions=%d", cleared_sessions)
        return 200, {
            "ok": True,
            "cleared_files": ["browser-history.json", "browser-pages.json"],
            "sessions_updated": cleared_sessions,
        }

    def _wipe_isolated_profile_dir(self, profile_dir: Path) -> list[str]:
        removed: list[str] = []
        if not profile_dir.exists() or os.path.islink(profile_dir):
            return removed
        resolved_root = self._profiles_root.resolve()
        resolved_profile = profile_dir.resolve()
        if not resolved_profile.is_relative_to(resolved_root) or resolved_profile == resolved_root:
            raise ValueError("Refusing to wipe directory outside isolated profiles root")
        for subdir in _PROFILE_SUBDIRS:
            base = resolved_profile / subdir if subdir else resolved_profile
            if not base.exists() or os.path.islink(base):
                continue
            for name in _PROFILE_DATA_TARGETS:
                target = base / name
                if not target.exists() and not target.is_symlink():
                    continue
                if target.is_symlink():
                    target.unlink()
                elif target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink()
                rel = f"{subdir}/{name}" if subdir else name
                removed.append(rel)
        return removed

    def clear_login_data(
        self, *, profile_id: str = "default", confirmed: bool = False
    ) -> tuple[int, dict[str, Any]]:
        if not confirmed:
            return 400, {
                "code": "request.confirmation_required",
                "error": {
                    "code": "request.confirmation_required",
                    "message": "Explicit confirmed=true is required to clear login data",
                },
            }
        safe_profile = "".join(ch for ch in profile_id if ch.isalnum() or ch in ("-", "_")) or "default"
        profile_dirs = [self._profiles_root / safe_profile]
        if safe_profile == "default":
            legacy_dir = self._profiles_root / "engine-default"
            if legacy_dir.exists() and not os.path.islink(legacy_dir):
                profile_dirs.append(legacy_dir)
        sessions = self._registry.all_sessions()

        for st in sessions:
            try:
                self._cdp.call("Page.stopLoading", {}, cdp_session_id=st.cdp_session_id, timeout_s=3.0)
            except Exception as exc:  # noqa: BLE001
                _LOG.debug("stop_loading_skipped session=%s error=%s", st.session_id, type(exc).__name__)

        cdp_failures: list[str] = []
        for st in sessions:
            try:
                self._cdp.call("Network.clearBrowserCookies", {}, cdp_session_id=st.cdp_session_id, timeout_s=5.0)
                self._cdp.call("Network.clearBrowserCache", {}, cdp_session_id=st.cdp_session_id, timeout_s=5.0)
                self._cdp.call(
                    "Storage.clearDataForOrigin",
                    {"origin": "*", "storageTypes": "all"},
                    cdp_session_id=st.cdp_session_id,
                    timeout_s=5.0,
                )
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("cdp_storage_clear_failed session=%s error=%s", st.session_id, type(exc).__name__)
                cdp_failures.append(st.session_id)

        if not sessions:
            try:
                self._cdp.call("Network.clearBrowserCookies", {}, timeout_s=5.0)
                self._cdp.call("Network.clearBrowserCache", {}, timeout_s=5.0)
                self._cdp.call(
                    "Storage.clearDataForOrigin",
                    {"origin": "*", "storageTypes": "all"},
                    timeout_s=5.0,
                )
            except Exception as exc:  # noqa: BLE001
                _LOG.debug("cdp_global_storage_clear_skipped error=%s", type(exc).__name__)

        removed_entries: list[str] = []
        try:
            for pdir in profile_dirs:
                removed_entries.extend(self._wipe_isolated_profile_dir(pdir))
        except OSError as exc:
            _LOG.warning("profile_dir_wipe_failed profile=%s error=%s", safe_profile, type(exc).__name__)
            return 500, {
                "code": "browser.clear_login_data_failed",
                "error": {
                    "code": "browser.clear_login_data_failed",
                    "message": "Failed to delete isolated profile login data from disk",
                },
            }

        if cdp_failures:
            return 502, {
                "code": "browser.clear_login_data_failed",
                "error": {
                    "code": "browser.clear_login_data_failed",
                    "message": "Failed to clear login data on active browser sessions",
                },
                "details": {"failed_sessions": cdp_failures, "removed_entries": removed_entries},
            }

        reloaded = 0
        for st in sessions:
            if st.mode != "idle" or (st.url and st.url != "about:blank"):
                try:
                    self._cdp.call(
                        "Page.reload",
                        {"ignoreCache": True},
                        cdp_session_id=st.cdp_session_id,
                        timeout_s=5.0,
                    )
                    reloaded += 1
                except Exception as exc:  # noqa: BLE001
                    _LOG.debug("reload_skipped session=%s error=%s", st.session_id, type(exc).__name__)

        _LOG.info("browser_login_data_cleared profile=%s removed=%d reloaded=%d", safe_profile, len(removed_entries), reloaded)
        return 200, {
            "ok": True,
            "profile_id": safe_profile,
            "removed_entries": removed_entries,
            "reloaded_sessions": reloaded,
        }
