"""Isolated settings and secret loader for plugins/soiadeck-ops-otlp-plugin."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_DEFAULT_POLL_INTERVAL_S = 2
_MIN_POLL_INTERVAL_S = 1
_MAX_POLL_INTERVAL_S = 300
_DEFAULT_SERVICE_NAME = "soiadeck"


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def normalize_collector_endpoint(raw: object) -> str:
    """Validate OTLP HTTP collector endpoint URL, returning empty string when unset/invalid."""
    if not isinstance(raw, str):
        return ""
    candidate = raw.strip()
    if not candidate or _has_control_chars(candidate):
        return ""
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    if parsed.username is not None or parsed.password is not None:
        return ""
    return candidate


def normalize_auth_header_name(raw: object) -> str:
    """Return a valid HTTP header name for exporter auth, defaulting to Authorization."""
    if not isinstance(raw, str):
        return "Authorization"
    candidate = raw.strip()
    if _HEADER_NAME_RE.fullmatch(candidate):
        return candidate
    return "Authorization"


def _read_json_dict(path: Path) -> dict[str, object]:
    if not path.exists() or path.is_symlink() or not path.is_file():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return dict(loaded) if isinstance(loaded, dict) else {}


@dataclass(frozen=True)
class ExporterConfig:
    """Immutable snapshot of public settings and 0600 secret auth header."""

    enabled: bool
    collector_endpoint: str
    auth_header_name: str
    auth_header_value: str
    poll_interval_seconds: int
    service_name: str
    auth_header_configured: bool

    def safe_summary(self) -> dict[str, object]:
        """Return public non-secret configuration state without secret header values."""
        return {
            "enabled": self.enabled,
            "collector_configured": bool(self.collector_endpoint),
            "collector_endpoint": self.collector_endpoint,
            "auth_header_name": self.auth_header_name,
            "auth_header_configured": self.auth_header_configured,
            "poll_interval_seconds": self.poll_interval_seconds,
            "service_name": self.service_name,
        }


def load_exporter_config(config_dir: Path, secrets_file: Path) -> ExporterConfig:
    """Load public settings.json and 0600 secrets.json safely without logging secrets."""
    raw_settings = _read_json_dict(config_dir / "settings.json")
    raw_secrets = _read_json_dict(secrets_file)

    enabled = bool(raw_settings.get("enabled", False)) is True and raw_settings.get("enabled") is True
    collector_endpoint = normalize_collector_endpoint(raw_settings.get("collector_endpoint"))
    auth_header_name = normalize_auth_header_name(raw_settings.get("auth_header_name"))

    raw_secret = raw_secrets.get("auth_header_value")
    auth_header_value = ""
    if isinstance(raw_secret, str) and raw_secret and not _has_control_chars(raw_secret):
        auth_header_value = raw_secret

    raw_interval = raw_settings.get("poll_interval_seconds", _DEFAULT_POLL_INTERVAL_S)
    if isinstance(raw_interval, int) and not isinstance(raw_interval, bool):
        poll_interval = max(_MIN_POLL_INTERVAL_S, min(_MAX_POLL_INTERVAL_S, raw_interval))
    else:
        poll_interval = _DEFAULT_POLL_INTERVAL_S

    raw_service = raw_settings.get("service_name", _DEFAULT_SERVICE_NAME)
    service_name = (
        raw_service.strip()[:64]
        if isinstance(raw_service, str) and raw_service.strip() and not _has_control_chars(raw_service)
        else _DEFAULT_SERVICE_NAME
    )

    return ExporterConfig(
        enabled=enabled,
        collector_endpoint=collector_endpoint,
        auth_header_name=auth_header_name,
        auth_header_value=auth_header_value,
        poll_interval_seconds=poll_interval,
        service_name=service_name,
        auth_header_configured=bool(auth_header_value),
    )


def resolve_config_paths() -> tuple[Path, Path]:
    """Resolve isolated plugin config directory and secrets.json path from environment."""
    config_dir = Path(os.environ.get("PLUGIN_CONFIG_DIR", ".")).resolve()
    secrets_raw = os.environ.get("PLUGIN_SECRETS_FILE", "").strip()
    secrets_file = Path(secrets_raw).resolve() if secrets_raw else (config_dir / "secrets.json")
    return config_dir, secrets_file
