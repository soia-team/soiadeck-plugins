from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from urllib.parse import urlparse

from ..runtime_context import current



_LOG = logging.getLogger("local_llm.market.http")
MARKET_TIMEOUT = 10
USER_AGENT = "soiadeck-market/1.0"
DEFAULT_MODELSCOPE_BASE = "https://modelscope.cn"
DEFAULT_HF_BASE = "https://huggingface.co"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_LOGGED_BASE_EVENTS: set[tuple[str, str, str]] = set()


def _validated_base_url(env_var, default_base, *, log_prefix):
    """Return a validated https or loopback-http base URL from env_var."""
    raw = current().env.get(env_var, "").strip().rstrip("/")
    if not raw:
        return default_base
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    valid = (
        bool(host)
        and not parsed.username
        and not parsed.password
        and (scheme == "https" or (scheme == "http" and host in _LOOPBACK_HOSTS))
    )
    if not valid:
        key = (env_var, "warn", raw)
        if key not in _LOGGED_BASE_EVENTS:
            _LOGGED_BASE_EVENTS.add(key)
            fallback_host = urlparse(default_base).hostname or "default"
            _LOG.warning(
                "%s_rejected scheme=%s host=%s fallback=%s",
                log_prefix,
                scheme or "none",
                host or "none",
                fallback_host,
            )
        return default_base
    if raw != default_base:
        key = (env_var, "info", raw)
        if key not in _LOGGED_BASE_EVENTS:
            _LOGGED_BASE_EVENTS.add(key)
            _LOG.info("%s_override host=%s", log_prefix, host)
    return raw


def modelscope_base_url():
    """Return the validated ModelScope base URL, allowing safe environment override."""
    return _validated_base_url(
        "SOIADECK_LLM_MODELSCOPE_BASE",
        DEFAULT_MODELSCOPE_BASE,
        log_prefix="modelscope_base",
    )


def hf_base_url():
    """Return the validated Hugging Face base URL, allowing safe environment override."""
    return _validated_base_url(
        "SOIADECK_LLM_HF_BASE",
        DEFAULT_HF_BASE,
        log_prefix="hf_base",
    )


def market_err_text(e):
    if isinstance(e, TimeoutError):
        return f"超时（{MARKET_TIMEOUT}s）"
    if isinstance(e, urllib.error.HTTPError):
        return f"上游返回 HTTP {e.code}"
    if isinstance(e, urllib.error.URLError):
        return f"连接失败：{e.reason}"
    if isinstance(e, ValueError):
        return "上游响应不是合法 JSON"
    return f"{type(e).__name__}: {e}"


def http_json(url, *, method="GET", payload=None, timeout=MARKET_TIMEOUT):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        return json.loads(resp.read().decode("utf-8", "replace"))


class MarketHttpAdapter:
    @property
    def timeout(self):
        return MARKET_TIMEOUT

    def http_json(self, url, *, method="GET", payload=None, timeout=None):
        return http_json(
            url,
            method=method,
            payload=payload,
            timeout=timeout if timeout is not None else MARKET_TIMEOUT,
        )

    def market_err_text(self, e):
        return market_err_text(e)
