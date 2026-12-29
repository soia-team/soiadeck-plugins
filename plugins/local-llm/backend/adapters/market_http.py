from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from urllib.parse import urlparse

from .._vendor.plugin_protocol import read_plugin_env
from ..messages import Message
from ..redaction import redact_line
from ..runtime_context import current

_LOG = logging.getLogger("local_llm.market.http")
MARKET_TIMEOUT = 10
# Real pages stay below 1 MB; parsing multiplies the size, and the process may use 256 MB.
MAX_ANSWER_BYTES = 8 << 20
USER_AGENT = "soiadeck-market/1.0"
DEFAULT_MODELSCOPE_BASE = "https://modelscope.cn"
DEFAULT_HF_BASE = "https://huggingface.co"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_LOGGED_BASE_EVENTS: set[tuple[str, str, str]] = set()


def _validated_base_url(env_var, default_base, *, log_prefix, legacy_env_var=None):
    """Return a validated https or loopback-http base URL from env_var."""
    raw = read_plugin_env(
        env_var,
        legacy_name=legacy_env_var,
        environ=current().env,
    ).rstrip("/")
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
        "SOIADECK_PLUGIN_LLM_MODELSCOPE_BASE",
        DEFAULT_MODELSCOPE_BASE,
        legacy_env_var="SOIADECK_LLM_MODELSCOPE_BASE",
        log_prefix="modelscope_base",
    )


def hf_base_url():
    """Return the validated Hugging Face base URL, allowing safe environment override."""
    return _validated_base_url(
        "SOIADECK_PLUGIN_LLM_HF_BASE",
        DEFAULT_HF_BASE,
        legacy_env_var="SOIADECK_LLM_HF_BASE",
        log_prefix="hf_base",
    )


class AnswerTooLargeError(ValueError):
    """The source sent more than this process is willing to hold."""


def read_limited(response, limit: int = MAX_ANSWER_BYTES) -> bytes:
    """Read a whole answer, but never more than *limit* bytes."""
    raw = response.read(limit + 1)
    if len(raw) > limit:
        raise AnswerTooLargeError(f"answer exceeds {limit} bytes")
    return raw


def describe_failure(error: BaseException) -> Message:
    """Turn a failed request into a sentence the page can translate."""
    if isinstance(error, AnswerTooLargeError):
        return Message("provider.market.source_answer_too_large", megabytes=MAX_ANSWER_BYTES >> 20)
    if isinstance(error, TimeoutError):
        return Message("provider.market.source_timeout", seconds=MARKET_TIMEOUT)
    if isinstance(error, urllib.error.HTTPError):
        return Message("provider.market.source_http_error", status=error.code)
    if isinstance(error, urllib.error.URLError):
        if isinstance(error.reason, TimeoutError):
            return Message("provider.market.source_timeout", seconds=MARKET_TIMEOUT)
        return Message("provider.market.source_unreachable", detail=redact_line(error.reason, limit=120))
    if isinstance(error, ValueError):
        return Message("provider.market.source_invalid_answer")
    return Message("provider.market.source_failed", detail=redact_line(type(error).__name__))


def http_json(url, *, method="GET", payload=None, timeout=MARKET_TIMEOUT):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(read_limited(resp).decode("utf-8", "replace"))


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

    def describe_failure(self, error):
        return describe_failure(error)
