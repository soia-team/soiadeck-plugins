"""Loopback client for SoiaDeck platform read-only request-journal query API."""

from __future__ import annotations

import json
import os
from typing import Any
import urllib.error
from urllib.parse import urlencode
import urllib.request

_QUERY_PATH = "/api/v1/platform/observability/requests"
_OBS_TOKEN_HEADER = "X-SoiaDeck-Plugin-Obs-Token"


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so scoped observability tokens never leave loopback."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(
    _NoRedirectHandler(),
    urllib.request.ProxyHandler({}),
)


def _normalize_loopback_base(raw: str) -> str:
    text = raw.strip().rstrip("/")
    if not text.startswith("http://127.0.0.1:"):
        return ""
    port_part = text[len("http://127.0.0.1:") :]
    if not port_part.isdigit():
        return ""
    port = int(port_part)
    return text if 1 <= port <= 65535 else ""


class JournalQueryError(RuntimeError):
    """Structured read failure when querying platform observability requests."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def fetch_request_journal(
    *,
    since_ms: int | None = None,
    limit: int = 200,
    timeout_s: float = 2.0,
) -> list[dict[str, Any]]:
    """Query metadata-only request rows via GET /api/v1/platform/observability/requests."""
    base_url = _normalize_loopback_base(os.environ.get("PLUGIN_PLATFORM_BASE_URL", ""))
    obs_token = os.environ.get("PLUGIN_PLATFORM_OBS_TOKEN", "").strip()
    if not base_url or not obs_token:
        raise JournalQueryError("platform_access_unconfigured")

    params: dict[str, str | int] = {"limit": max(1, min(200, int(limit)))}
    if since_ms is not None and since_ms >= 0:
        params["since"] = int(since_ms)
    url = f"{base_url}{_QUERY_PATH}?{urlencode(params)}"
    req = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "application/json",
            _OBS_TOKEN_HEADER: obs_token,
        },
    )
    try:
        with _OPENER.open(req, timeout=timeout_s) as resp:
            raw = resp.read(2 * 1024 * 1024)
            status = int(getattr(resp, "status", 200))
    except urllib.error.HTTPError as exc:
        raise JournalQueryError(f"platform_http_{exc.code}") from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise JournalQueryError("platform_unreachable") from exc

    if status != 200:
        raise JournalQueryError(f"platform_http_{status}")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise JournalQueryError("platform_invalid_json") from exc
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise JournalQueryError("platform_invalid_payload")
    return [dict(item) for item in items if isinstance(item, dict)]
