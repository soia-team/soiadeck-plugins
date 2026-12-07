"""Pure stdlib OTLP/HTTP JSON exporter client."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Mapping


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so secret exporter headers never follow redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(
    _NoRedirectHandler(),
    urllib.request.ProxyHandler({}),
)


def send_otlp_traces(
    endpoint: str,
    payload: Mapping[str, Any],
    *,
    auth_header_name: str = "Authorization",
    auth_header_value: str = "",
    timeout_s: float = 3.0,
) -> tuple[bool, str | None]:
    """POST OTLP/HTTP JSON traces to the configured collector without logging secrets."""
    if not endpoint:
        return False, "collector_unconfigured"
    encoded = json.dumps(dict(payload), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    if auth_header_value and auth_header_name:
        headers[auth_header_name] = auth_header_value
    req = urllib.request.Request(endpoint, data=encoded, headers=headers, method="POST")
    try:
        with _OPENER.open(req, timeout=timeout_s) as resp:
            resp.read(4096)
            status = int(getattr(resp, "status", 200))
        if 200 <= status < 300:
            return True, None
        return False, f"collector_http_{status}"
    except urllib.error.HTTPError as exc:
        return False, f"collector_http_{exc.code}"
    except (urllib.error.URLError, OSError, TimeoutError):
        return False, "collector_unreachable"
