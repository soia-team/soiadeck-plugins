"""Async webhook dispatcher with bounded retry, dedupe, and sanitized telemetry."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import json
import queue
import sys
import threading
import time
from typing import Any, Callable
import urllib.error
import urllib.request

from channels import ChannelDispatchSpec, build_enabled_specs, parse_channel_api_error
from config_store import PluginChannelConfig, PluginConfigStore
from sanitizer import SanitizedNotification

DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_SCHEDULE_S = (0.15, 0.45)
DEFAULT_HTTP_TIMEOUT_S = 5.0
MAX_QUEUE_ITEMS = 256
MAX_DEDUPE_ENTRIES = 512


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Fail-closed redirect handler preventing outbound SSRF hops."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "redirect_blocked",
            headers,
            fp,
        )


_OPENER = urllib.request.build_opener(_NoRedirectHandler())


@dataclass(frozen=True)
class HttpPostResult:
    """Outcome of a single outbound HTTP webhook POST without exposing URLs or secrets."""

    ok: bool
    retryable: bool
    status_code: int
    error_code: str | None = None


def default_http_post(spec: ChannelDispatchSpec, timeout_s: float) -> HttpPostResult:
    """Execute one HTTP POST request without redirects and inspect response safely."""
    body_bytes = json.dumps(spec.body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        spec.url,
        data=body_bytes,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "SoiaDeck-WebhookNotify/0.1.0",
        },
    )
    try:
        with _OPENER.open(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read(16384)
        api_err = parse_channel_api_error(spec.channel, raw)
        if api_err is not None:
            return HttpPostResult(ok=False, retryable=False, status_code=status, error_code=api_err)
        if 200 <= status < 300:
            return HttpPostResult(ok=True, retryable=False, status_code=status)
        retryable = status == 429 or status >= 500
        return HttpPostResult(
            ok=False,
            retryable=retryable,
            status_code=status,
            error_code=f"http_{status}",
        )
    except urllib.error.HTTPError as exc:
        status = int(getattr(exc, "code", 502) or 502)
        exc.close()
        retryable = status == 429 or status >= 500
        return HttpPostResult(
            ok=False,
            retryable=retryable,
            status_code=status,
            error_code=f"http_{status}",
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return HttpPostResult(
            ok=False,
            retryable=True,
            status_code=0,
            error_code=f"network_{type(exc).__name__.lower()}",
        )


class WebhookDispatcher:
    """Asynchronous bounded-retry outbound dispatcher for IM webhooks."""

    def __init__(
        self,
        config_store: PluginConfigStore,
        *,
        sender: Callable[[ChannelDispatchSpec, float], HttpPostResult] | None = None,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        backoff_schedule_s: tuple[float, ...] = DEFAULT_BACKOFF_SCHEDULE_S,
        timeout_s: float = DEFAULT_HTTP_TIMEOUT_S,
        log_fn: Callable[[str, str], None] | None = None,
    ) -> None:
        self._config_store = config_store
        self._sender = default_http_post if sender is None else sender
        self._max_attempts = max(1, int(max_attempts))
        self._backoff = backoff_schedule_s
        self._timeout_s = timeout_s
        self._log_fn = log_fn
        self._queue: queue.Queue[SanitizedNotification | None] = queue.Queue(maxsize=MAX_QUEUE_ITEMS)
        self._stop_event = threading.Event()
        self._stats_lock = threading.Lock()
        self._seen_events: OrderedDict[str, None] = OrderedDict()
        self._delivered_total = 0
        self._retried_total = 0
        self._failed_total = 0
        self._skipped_total = 0
        self._last_error_code = ""
        self._channel_stats: dict[str, dict[str, Any]] = {
            ch: {"delivered": 0, "retried": 0, "failed": 0, "last_error_code": ""}
            for ch in ("feishu", "wecom", "telegram")
        }
        self._worker = threading.Thread(
            target=self._run_loop,
            name="soiadeck-notify-webhook-plugin-dispatcher",
            daemon=True,
        )
        self._worker.start()

    def _log(self, level: str, message: str) -> None:
        if self._log_fn is not None:
            self._log_fn(level, message)
            return
        sys.stderr.write(f"[{level}] soiadeck-notify-webhook-plugin: {message}\n")
        sys.stderr.flush()

    def _is_enabled_for_event(self, cfg: PluginChannelConfig, event_kind: str) -> bool:
        if event_kind == "needs_me":
            return cfg.notify_needs_me
        if event_kind == "turn_completed":
            return cfg.notify_turn_completed
        if event_kind == "failure":
            return cfg.notify_turn_failed
        return False

    def enqueue(self, notification: SanitizedNotification) -> tuple[bool, str]:
        """Accept a sanitized notification if not duplicate or throttled."""
        with self._stats_lock:
            if notification.event_id in self._seen_events:
                self._skipped_total += 1
                return False, "duplicate"
            self._seen_events[notification.event_id] = None
            while len(self._seen_events) > MAX_DEDUPE_ENTRIES:
                self._seen_events.popitem(last=False)
        try:
            self._queue.put_nowait(notification)
            return True, "queued"
        except queue.Full:
            with self._stats_lock:
                self._failed_total += 1
                self._last_error_code = "queue_full"
            self._log("WARNING", "outbound queue full, dropped notification event")
            return False, "queue_full"

    def _deliver_one_channel(self, spec: ChannelDispatchSpec) -> None:
        last_error = "unknown_error"
        for attempt in range(1, self._max_attempts + 1):
            result = self._sender(spec, self._timeout_s)
            if result.ok:
                with self._stats_lock:
                    self._delivered_total += 1
                    self._channel_stats[spec.channel]["delivered"] += 1
                self._log(
                    "INFO",
                    f"delivered channel={spec.channel} attempt={attempt} status={result.status_code}",
                )
                return
            last_error = result.error_code or "delivery_failed"
            if not result.retryable or attempt >= self._max_attempts:
                break
            delay = self._backoff[min(attempt - 1, len(self._backoff) - 1)] if self._backoff else 0.0
            with self._stats_lock:
                self._retried_total += 1
                self._channel_stats[spec.channel]["retried"] += 1
            self._log(
                "WARNING",
                f"retry channel={spec.channel} attempt={attempt} reason={last_error}",
            )
            if self._stop_event.wait(delay):
                break
        with self._stats_lock:
            self._failed_total += 1
            self._last_error_code = f"{spec.channel}:{last_error}"
            ch = self._channel_stats[spec.channel]
            ch["failed"] += 1
            ch["last_error_code"] = last_error
        self._log(
            "ERROR",
            f"failed channel={spec.channel} reason={last_error}",
        )

    def _process_notification(self, notification: SanitizedNotification) -> None:
        cfg = self._config_store.snapshot()
        if not self._is_enabled_for_event(cfg, notification.event_kind):
            with self._stats_lock:
                self._skipped_total += 1
            return
        resolved_link = notification.jump_link
        if cfg.app_base_url and not resolved_link.startswith("http"):
            resolved_link = f"{cfg.app_base_url.rstrip('/')}/{resolved_link.lstrip('/')}"
        effective = SanitizedNotification(
            event_id=notification.event_id,
            notification_id=notification.notification_id,
            event_kind=notification.event_kind,
            type_id=notification.type_id,
            severity=notification.severity,
            title=notification.title,
            jump_link=resolved_link,
            created_at=notification.created_at,
        )
        specs, cfg_errors = build_enabled_specs(cfg, effective)
        for channel_name, err_code in cfg_errors:
            with self._stats_lock:
                self._failed_total += 1
                self._last_error_code = f"{channel_name}:{err_code}"
                ch = self._channel_stats[channel_name]
                ch["failed"] += 1
                ch["last_error_code"] = err_code
            self._log("ERROR", f"invalid config channel={channel_name} reason={err_code}")
        if not specs and not cfg_errors:
            with self._stats_lock:
                self._skipped_total += 1
            return
        for spec in specs:
            if self._stop_event.is_set():
                return
            self._deliver_one_channel(spec)

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                item = self._queue.get(timeout=0.25)
            except queue.Empty:
                continue
            try:
                if item is None:
                    return
                self._process_notification(item)
            except Exception as exc:  # noqa: BLE001
                with self._stats_lock:
                    self._failed_total += 1
                    self._last_error_code = type(exc).__name__
                self._log("ERROR", f"dispatch error type={type(exc).__name__}")
            finally:
                self._queue.task_done()

    def wait_idle(self, timeout_s: float = 5.0) -> bool:
        """Wait until queued events finish dispatching (mainly for tests)."""
        deadline = time.monotonic() + max(0.0, timeout_s)
        while self._queue.unfinished_tasks > 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        return self._queue.unfinished_tasks == 0

    def stop(self) -> None:
        """Signal dispatcher background thread to stop."""
        self._stop_event.set()
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        if self._worker.is_alive():
            self._worker.join(timeout=1.0)

    def snapshot_stats(self) -> dict[str, Any]:
        """Return strictly non-secret delivery statistics."""
        with self._stats_lock:
            return {
                "delivered_total": self._delivered_total,
                "retried_total": self._retried_total,
                "failed_total": self._failed_total,
                "skipped_total": self._skipped_total,
                "last_error_code": self._last_error_code or None,
                "channels": {k: dict(v) for k, v in self._channel_stats.items()},
            }

    def self_reported_counters(self) -> list[dict[str, Any]]:
        """Format delivery counters for Plugin Center /_internal/health telemetry."""
        stats = self.snapshot_stats()
        failed = int(stats["failed_total"])
        retried = int(stats["retried_total"])
        last_err = stats.get("last_error_code")
        return [
            {
                "key": "webhook_delivered",
                "label": "Webhook Delivered",
                "count": int(stats["delivered_total"]),
                "tone": "good",
            },
            {
                "key": "webhook_retried",
                "label": "Webhook Retried",
                "count": retried,
                "tone": "warn" if retried > 0 else "neutral",
            },
            {
                "key": "webhook_failed",
                "label": "Webhook Failed",
                "count": failed,
                "tone": "bad" if failed > 0 else "neutral",
                **({"note": str(last_err)} if failed > 0 and last_err else {}),
            },
            {
                "key": "webhook_skipped",
                "label": "Webhook Skipped",
                "count": int(stats["skipped_total"]),
                "tone": "neutral",
            },
        ]
