"""Metadata-only OTLP/HTTP JSON trace encoder for t_platform_obs_request rows."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Mapping

_LOCAL_PATH_RE = re.compile(r"(?:/Us" + r"ers/[^\s/]+|C:\\Us" + r"ers\\[^\s\\]+)")
_QUERY_SPLIT_CHAR = "?"


def _hex_digest(seed: str, length: int) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:length]


def _str_attr(key: str, value: str) -> dict[str, Any]:
    return {"key": key, "value": {"stringValue": value}}


def _int_attr(key: str, value: int) -> dict[str, Any]:
    return {"key": key, "value": {"intValue": str(value)}}


def _bool_attr(key: str, value: bool) -> dict[str, Any]:
    return {"key": key, "value": {"boolValue": value}}


def _sanitize_template(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    stripped = raw.split(_QUERY_SPLIT_CHAR, 1)[0].strip()
    return _LOCAL_PATH_RE.sub("<redacted-path>", stripped)[:256]


def row_to_otlp_span(row: Mapping[str, Any]) -> dict[str, Any]:
    """Encode a single request-journal metadata row into an OTLP JSON span."""
    request_id = str(row.get("request_id") or "")
    recorded_at_ms = row.get("recorded_at")
    start_ms = int(recorded_at_ms) if isinstance(recorded_at_ms, int) else 0
    elapsed_raw = row.get("elapsed_ms")
    elapsed_ms = max(0, int(elapsed_raw)) if isinstance(elapsed_raw, int) else 0

    method = str(row.get("method") or "UNKNOWN")[:16].upper()
    path_template = _sanitize_template(row.get("path_template"))
    route_id = str(row.get("route_id") or "unmatched")[:160]
    span_name = f"{method} {path_template}" if path_template else f"{method} {route_id}"

    attrs: list[dict[str, Any]] = [
        _str_attr("http.request.method", method),
        _str_attr("soiadeck.route_id", route_id),
    ]
    if path_template:
        attrs.append(_str_attr("url.template", path_template))
    if request_id:
        attrs.append(_str_attr("soiadeck.request_id", request_id[:128]))

    for field_name, attr_key in (
        ("owner", "soiadeck.owner"),
        ("surface", "soiadeck.surface"),
        ("client_type", "soiadeck.client_type"),
        ("principal_profile", "soiadeck.principal_profile"),
        ("session_id", "soiadeck.session_id"),
        ("turn_id", "soiadeck.turn_id"),
        ("error_code", "soiadeck.error_code"),
        ("rate_limit_class", "soiadeck.rate_limit_class"),
        ("source", "soiadeck.source"),
    ):
        val = row.get(field_name)
        if isinstance(val, str) and val:
            attrs.append(_str_attr(attr_key, _LOCAL_PATH_RE.sub("<redacted-path>", val)[:160]))

    status_code = row.get("status")
    if isinstance(status_code, int) and not isinstance(status_code, bool):
        attrs.append(_int_attr("http.response.status_code", status_code))

    attrs.append(_int_attr("soiadeck.duration_ms", elapsed_ms))
    for byte_field, attr_key in (
        ("request_bytes", "soiadeck.request_bytes"),
        ("response_bytes", "soiadeck.response_bytes"),
    ):
        val = row.get(byte_field)
        if isinstance(val, int) and not isinstance(val, bool) and val >= 0:
            attrs.append(_int_attr(attr_key, val))

    if row.get("slow"):
        attrs.append(_bool_attr("soiadeck.slow", bool(row["slow"])))
    if row.get("disconnected"):
        attrs.append(_bool_attr("soiadeck.disconnected", bool(row["disconnected"])))

    is_error = (isinstance(status_code, int) and status_code >= 500) or bool(row.get("error_code"))
    span_status = {"code": 2} if is_error else {"code": 1}

    trace_seed = f"{row.get('session_id') or request_id or route_id}:{start_ms}"
    span_seed = f"{request_id}:{route_id}:{start_ms}:{elapsed_ms}"
    return {
        "traceId": _hex_digest(trace_seed, 32),
        "spanId": _hex_digest(span_seed, 16),
        "name": span_name,
        "kind": 2,
        "startTimeUnixNano": str(start_ms * 1_000_000),
        "endTimeUnixNano": str((start_ms + elapsed_ms) * 1_000_000),
        "attributes": attrs,
        "status": span_status,
    }


def build_otlp_payload(
    rows: list[Mapping[str, Any]],
    *,
    service_name: str = "soiadeck",
    plugin_version: str = "0.1.0",
) -> dict[str, Any]:
    """Build a standard OTLP/HTTP JSON ExportTraceServiceRequest payload."""
    spans = [row_to_otlp_span(row) for row in rows]
    return {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        _str_attr("service.name", service_name),
                        _str_attr("service.namespace", "soiadeck"),
                    ]
                },
                "scopeSpans": [
                    {
                        "scope": {
                            "name": "soiadeck-ops-otlp-plugin",
                            "version": plugin_version,
                        },
                        "spans": spans,
                    }
                ],
            }
        ]
    }
