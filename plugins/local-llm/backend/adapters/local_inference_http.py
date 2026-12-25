from __future__ import annotations

import json
import urllib.error
import urllib.request

from ..ports.local_inference_http import LocalInferenceHttpError

DETAIL_LIMIT = 300
MAX_PROBE_BYTES = 1 << 20

_JSON_HEADERS = {"Content-Type": "application/json"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_NO_REDIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _urlopen_no_redirect(request, *, timeout):
    return _NO_REDIRECT_OPENER.open(request, timeout=timeout)


def error_detail(error) -> str:
    try:
        return " ".join(error.read(MAX_PROBE_BYTES).decode("utf-8", "replace").split())[:DETAIL_LIMIT]
    except Exception:  # noqa: BLE001
        return ""


def _post(opener, url, payload, *, headers, timeout):
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), headers=headers, method="POST"
    )
    try:
        return opener(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        try:
            detail = error_detail(error)
        finally:
            error.close()
        raise LocalInferenceHttpError(error.code, detail) from error


def open_chat_upstream(url, payload, *, token=None, timeout, extra_headers=None):
    headers = dict(_JSON_HEADERS)
    if token:
        headers["Authorization"] = "Bearer " + token
    if extra_headers:
        headers.update({str(k): str(v) for k, v in extra_headers.items()})
    return _post(
        _urlopen_no_redirect,
        url,
        payload,
        headers=headers,
        timeout=timeout,
    )


def open_model_probe(url, payload, *, timeout):
    return _post(
        _NO_PROXY_OPENER.open,
        url,
        payload,
        headers=dict(_JSON_HEADERS),
        timeout=timeout,
    )


def probe_json_detail(url: str, *, timeout: float = 0.5) -> tuple[int | None, dict | None, str | None]:
    """Read-only GET returning (status, json_dict, error_kind) where error_kind is 'timeout' or None."""
    request = urllib.request.Request(url, method="GET")
    try:
        with _urlopen_no_redirect(request, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            data = json.loads(resp.read(MAX_PROBE_BYTES).decode("utf-8", "replace"))
            return status, data if isinstance(data, dict) else None, None
    except urllib.error.HTTPError as error:
        status = error.code
        error.close()
        return status, None, None
    except TimeoutError:
        return None, None, "timeout"
    except urllib.error.URLError as error:
        return None, None, "timeout" if isinstance(error.reason, TimeoutError) else None
    except Exception:  # noqa: BLE001 - unreachable or invalid JSON degrades cleanly
        return None, None, None


def probe_json(url: str, *, timeout: float = 0.5) -> tuple[int | None, dict | None]:
    """Read-only GET against a local inference endpoint returning (status, json_dict)."""
    status, data, _error = probe_json_detail(url, timeout=timeout)
    return status, data


class LocalInferenceHttpAdapter:
    def open_chat_upstream(
        self, url, payload, *, token=None, timeout, extra_headers=None
    ):
        return open_chat_upstream(
            url, payload, token=token, timeout=timeout, extra_headers=extra_headers
        )

    def open_model_probe(self, url, payload, *, timeout):
        return open_model_probe(url, payload, timeout=timeout)

    def probe_json(
        self, url: str, *, timeout: float = 0.5
    ) -> tuple[int | None, dict | None]:
        return probe_json(url, timeout=timeout)

    def probe_json_detail(
        self, url: str, *, timeout: float = 0.5
    ) -> tuple[int | None, dict | None, str | None]:
        return probe_json_detail(url, timeout=timeout)
