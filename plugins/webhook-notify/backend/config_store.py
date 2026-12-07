"""Settings and 0600 secrets loader plus strict outbound URL validation."""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import json
import os
from pathlib import Path
import threading
from typing import Any, Mapping
from urllib.parse import urlsplit

DEFAULT_TELEGRAM_API_BASE = "https://api.telegram.org"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def validate_endpoint_url(raw_url: str, *, allow_empty: bool = False) -> tuple[bool, str | None]:
    """Validate an outbound webhook or API origin URL.

    Allows HTTPS endpoints and explicit loopback HTTP endpoints for local stubs.
    """
    value = raw_url.strip()
    if not value:
        return (True, None) if allow_empty else (False, "url_empty")
    if _has_control_chars(value):
        return False, "url_control_chars"
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False, "url_parse_failed"
    scheme = (parsed.scheme or "").lower()
    if parsed.username or parsed.password:
        return False, "url_userinfo_forbidden"
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        return False, "url_missing_host"
    if scheme == "https":
        try:
            ip = ipaddress.ip_address(hostname)
            if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
                return False, "url_host_forbidden"
        except ValueError:
            pass
        return True, None
    if scheme == "http":
        if hostname in _LOOPBACK_HOSTS:
            return True, None
        return False, "url_plaintext_non_loopback_forbidden"
    return False, "url_scheme_forbidden"


def _read_json_mapping(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return dict(data) if isinstance(data, dict) else {}


@dataclass(frozen=True)
class PluginChannelConfig:
    """Resolved channel switches, endpoints, and secret flags (immutable snapshot)."""

    notify_needs_me: bool = True
    notify_turn_completed: bool = True
    notify_turn_failed: bool = True
    app_base_url: str = ""
    feishu_enabled: bool = False
    feishu_webhook_url: str = ""
    feishu_signing_secret: str = ""
    wecom_enabled: bool = False
    wecom_webhook_url: str = ""
    telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    telegram_api_base_url: str = DEFAULT_TELEGRAM_API_BASE

    def public_summary(self) -> dict[str, Any]:
        """Return strictly non-secret configuration state for diagnostics."""
        return {
            "events": {
                "needs_me": self.notify_needs_me,
                "turn_completed": self.notify_turn_completed,
                "failure": self.notify_turn_failed,
            },
            "channels": {
                "feishu": {
                    "enabled": self.feishu_enabled,
                    "webhook_configured": bool(self.feishu_webhook_url),
                    "signing_secret_configured": bool(self.feishu_signing_secret),
                },
                "wecom": {
                    "enabled": self.wecom_enabled,
                    "webhook_configured": bool(self.wecom_webhook_url),
                },
                "telegram": {
                    "enabled": self.telegram_enabled,
                    "bot_token_configured": bool(self.telegram_bot_token),
                    "chat_id_configured": bool(self.telegram_chat_id),
                },
            },
        }


class PluginConfigStore:
    """Thread-safe reader for PLUGIN_CONFIG_DIR/settings.json and PLUGIN_SECRETS_FILE."""

    def __init__(
        self,
        *,
        config_dir: Path | None = None,
        secrets_file: Path | None = None,
    ) -> None:
        env_cfg = os.environ.get("PLUGIN_CONFIG_DIR", "").strip()
        env_sec = os.environ.get("PLUGIN_SECRETS_FILE", "").strip()
        self._config_dir = config_dir if config_dir is not None else (Path(env_cfg) if env_cfg else None)
        if secrets_file is not None:
            self._secrets_file: Path | None = secrets_file
        elif env_sec:
            self._secrets_file = Path(env_sec)
        elif self._config_dir is not None:
            self._secrets_file = self._config_dir / "secrets.json"
        else:
            self._secrets_file = None
        self._lock = threading.RLock()
        self._cached = self._load_from_disk()

    def _load_from_disk(self) -> PluginChannelConfig:
        settings: Mapping[str, Any] = {}
        secrets: Mapping[str, Any] = {}
        if self._config_dir is not None:
            settings = _read_json_mapping(self._config_dir / "settings.json")
        if self._secrets_file is not None:
            secrets = _read_json_mapping(self._secrets_file)
        return self._build_config(settings, secrets)

    @staticmethod
    def _build_config(settings: Mapping[str, Any], secrets: Mapping[str, Any]) -> PluginChannelConfig:
        base_url = str(settings.get("app_base_url") or "").strip().rstrip("/")
        if base_url:
            ok, _ = validate_endpoint_url(base_url, allow_empty=True)
            if not ok:
                base_url = ""
        tg_base = str(settings.get("telegram_api_base_url") or DEFAULT_TELEGRAM_API_BASE).strip().rstrip("/")
        if not tg_base:
            tg_base = DEFAULT_TELEGRAM_API_BASE
        return PluginChannelConfig(
            notify_needs_me=bool(settings.get("notify_needs_me", True)),
            notify_turn_completed=bool(settings.get("notify_turn_completed", True)),
            notify_turn_failed=bool(settings.get("notify_turn_failed", True)),
            app_base_url=base_url,
            feishu_enabled=bool(settings.get("feishu_enabled", False)),
            feishu_webhook_url=str(secrets.get("feishu_webhook_url") or "").strip(),
            feishu_signing_secret=str(secrets.get("feishu_signing_secret") or "").strip(),
            wecom_enabled=bool(settings.get("wecom_enabled", False)),
            wecom_webhook_url=str(secrets.get("wecom_webhook_url") or "").strip(),
            telegram_enabled=bool(settings.get("telegram_enabled", False)),
            telegram_bot_token=str(secrets.get("telegram_bot_token") or "").strip(),
            telegram_chat_id=str(settings.get("telegram_chat_id") or "").strip(),
            telegram_api_base_url=tg_base,
        )

    def reload(self) -> PluginChannelConfig:
        """Reload both non-secret settings and 0600 secrets from disk."""
        with self._lock:
            self._cached = self._load_from_disk()
            return self._cached

    def snapshot(self) -> PluginChannelConfig:
        """Return latest in-memory config snapshot, reloading cleanly from disk."""
        return self.reload()
