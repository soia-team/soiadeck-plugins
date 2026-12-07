"""Channel payload formatters and target builders for Feishu, WeCom, and Telegram."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import quote

from config_store import PluginChannelConfig, validate_endpoint_url
from sanitizer import SanitizedNotification


@dataclass(frozen=True)
class ChannelDispatchSpec:
    """Resolved HTTP dispatch payload and URL for one enabled IM channel."""

    channel: str
    url: str
    body: dict[str, Any]


def format_message_text(notification: SanitizedNotification) -> str:
    """Render title and jump link only without body or sensitive context."""
    return f"{notification.title}\n{notification.jump_link}"


def feishu_signature(secret: str, timestamp_s: int) -> str:
    """Compute Feishu custom bot HMAC-SHA256 webhook signature."""
    string_to_sign = f"{timestamp_s}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("ascii")


def build_feishu_spec(
    cfg: PluginChannelConfig,
    notification: SanitizedNotification,
    *,
    timestamp_s: int | None = None,
) -> tuple[ChannelDispatchSpec | None, str | None]:
    """Build Feishu custom bot webhook payload."""
    if not cfg.feishu_enabled:
        return None, None
    ok, reason = validate_endpoint_url(cfg.feishu_webhook_url)
    if not ok:
        return None, reason or "feishu_url_invalid"
    body: dict[str, Any] = {
        "msg_type": "text",
        "content": {"text": format_message_text(notification)},
    }
    if cfg.feishu_signing_secret:
        ts = int(time.time()) if timestamp_s is None else int(timestamp_s)
        body["timestamp"] = str(ts)
        body["sign"] = feishu_signature(cfg.feishu_signing_secret, ts)
    return ChannelDispatchSpec(channel="feishu", url=cfg.feishu_webhook_url, body=body), None


def build_wecom_spec(
    cfg: PluginChannelConfig,
    notification: SanitizedNotification,
) -> tuple[ChannelDispatchSpec | None, str | None]:
    """Build WeCom group bot webhook payload."""
    if not cfg.wecom_enabled:
        return None, None
    ok, reason = validate_endpoint_url(cfg.wecom_webhook_url)
    if not ok:
        return None, reason or "wecom_url_invalid"
    body: dict[str, Any] = {
        "msgtype": "text",
        "text": {"content": format_message_text(notification)},
    }
    return ChannelDispatchSpec(channel="wecom", url=cfg.wecom_webhook_url, body=body), None


def build_telegram_spec(
    cfg: PluginChannelConfig,
    notification: SanitizedNotification,
) -> tuple[ChannelDispatchSpec | None, str | None]:
    """Build Telegram Bot sendMessage endpoint URL and JSON payload."""
    if not cfg.telegram_enabled:
        return None, None
    if not cfg.telegram_bot_token:
        return None, "telegram_token_missing"
    if not cfg.telegram_chat_id:
        return None, "telegram_chat_id_missing"
    ok, reason = validate_endpoint_url(cfg.telegram_api_base_url)
    if not ok:
        return None, reason or "telegram_base_url_invalid"
    encoded_token = quote(cfg.telegram_bot_token, safe=":-_")
    endpoint = f"{cfg.telegram_api_base_url.rstrip('/')}/bot{encoded_token}/sendMessage"
    body: dict[str, Any] = {
        "chat_id": cfg.telegram_chat_id,
        "text": format_message_text(notification),
        "disable_web_page_preview": True,
    }
    return ChannelDispatchSpec(channel="telegram", url=endpoint, body=body), None


def build_enabled_specs(
    cfg: PluginChannelConfig,
    notification: SanitizedNotification,
    *,
    timestamp_s: int | None = None,
) -> tuple[list[ChannelDispatchSpec], list[tuple[str, str]]]:
    """Return valid dispatch specs and configuration errors for enabled channels."""
    specs: list[ChannelDispatchSpec] = []
    errors: list[tuple[str, str]] = []
    feishu_spec, feishu_err = build_feishu_spec(cfg, notification, timestamp_s=timestamp_s)
    if feishu_spec is not None:
        specs.append(feishu_spec)
    elif feishu_err is not None:
        errors.append(("feishu", feishu_err))

    wecom_spec, wecom_err = build_wecom_spec(cfg, notification)
    if wecom_spec is not None:
        specs.append(wecom_spec)
    elif wecom_err is not None:
        errors.append(("wecom", wecom_err))

    telegram_spec, telegram_err = build_telegram_spec(cfg, notification)
    if telegram_spec is not None:
        specs.append(telegram_spec)
    elif telegram_err is not None:
        errors.append(("telegram", telegram_err))
    return specs, errors


def parse_channel_api_error(channel: str, raw_body: bytes) -> str | None:
    """Inspect JSON webhook acknowledgment body for channel-level error codes."""
    if not raw_body:
        return None
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(parsed, dict):
        return None
    if channel == "feishu":
        for key in ("code", "StatusCode"):
            val = parsed.get(key)
            if isinstance(val, int) and val != 0:
                return f"feishu_api_error_{val}"
    elif channel == "wecom":
        errcode = parsed.get("errcode")
        if isinstance(errcode, int) and errcode != 0:
            return f"wecom_api_error_{errcode}"
    elif channel == "telegram":
        if parsed.get("ok") is False:
            err_code = parsed.get("error_code")
            if isinstance(err_code, int):
                return f"telegram_api_error_{err_code}"
            return "telegram_api_error"
    return None
