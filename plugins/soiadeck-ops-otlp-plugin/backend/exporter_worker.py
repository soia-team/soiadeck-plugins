"""Single-flight OTLP batch scheduler, watermark cursor, and failure counters."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable

from .config import ExporterConfig, load_exporter_config, resolve_config_paths
from .journal_client import JournalQueryError, fetch_request_journal
from .otlp_client import send_otlp_traces
from .otlp_formatter import build_otlp_payload

_LOGGER = logging.getLogger("soiadeck_ops_otlp_plugin.worker")
_SELF_JOURNAL_ROUTE = "platform.observability-requests.read"
_MAX_SEEN_IDS = 512


def _now_ms() -> int:
    return int(time.time() * 1000)


class ExporterWorker:
    """Polls platform request journal metadata and exports OTLP spans when enabled."""

    def __init__(
        self,
        *,
        data_dir: Path,
        config_loader: Callable[[], ExporterConfig] | None = None,
        plugin_version: str = "0.1.0",
        startup_grace_seconds: float = 5.0,
        monotonic_clock: Callable[[], float] | None = None,
    ) -> None:
        self._data_dir = data_dir
        self._cursor_file = data_dir / "cursor.json"
        self._plugin_version = plugin_version
        self._config_loader = config_loader or (lambda: load_exporter_config(*resolve_config_paths()))
        self._startup_grace_seconds = max(0.0, float(startup_grace_seconds))
        self._monotonic = monotonic_clock or time.monotonic
        self._state_lock = threading.Lock()
        self._export_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None

        self._config = self._config_loader()
        self._last_recorded_at, self._seen_ids = self._load_cursor()
        self._started_at: float | None = None
        self._platform_ready = False
        self._exported_spans = 0
        self._export_failures = 0
        self._last_export_at: int | None = None
        self._last_error_code: str | None = None
        self._config_reloaded = False

    def _load_cursor(self) -> tuple[int, list[str]]:
        if not self._cursor_file.exists() or self._cursor_file.is_symlink():
            return _now_ms(), []
        try:
            doc = json.loads(self._cursor_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return _now_ms(), []
        if not isinstance(doc, dict):
            return _now_ms(), []
        ts = doc.get("last_recorded_at")
        seen = doc.get("seen_ids")
        if isinstance(ts, int) and not isinstance(ts, bool) and ts >= 0:
            cleaned_ids = [str(item) for item in seen if isinstance(item, str)][:_MAX_SEEN_IDS] if isinstance(seen, list) else []
            return ts, cleaned_ids
        return _now_ms(), []

    def _persist_cursor(self, last_recorded_at: int, seen_ids: list[str]) -> None:
        self._data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self._data_dir / f".cursor.{os.getpid()}.tmp"
        payload = json.dumps(
            {
                "last_recorded_at": int(last_recorded_at),
                "seen_ids": list(seen_ids[-_MAX_SEEN_IDS:]),
            },
            separators=(",", ":"),
        )
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                fd = -1
                handle.write(payload)
            os.replace(tmp, self._cursor_file)
            os.chmod(self._cursor_file, 0o600)
        except OSError:
            if fd >= 0:
                os.close(fd)

    def start(self) -> None:
        with self._state_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._started_at = self._monotonic()
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop,
                name="soiadeck-ops-otlp-plugin-worker",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def reload_config(self) -> dict[str, Any]:
        new_cfg = self._config_loader()
        with self._state_lock:
            was_enabled = self._config.enabled
            self._config = new_cfg
            self._config_reloaded = True
            if new_cfg.enabled and not was_enabled:
                self._last_recorded_at = min(self._last_recorded_at, _now_ms())
        self._wake_event.set()
        return self.status_snapshot()

    def _in_startup_grace(self) -> bool:
        with self._state_lock:
            if self._platform_ready or self._started_at is None or self._startup_grace_seconds <= 0.0:
                return False
            return (self._monotonic() - self._started_at) < self._startup_grace_seconds

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            with self._state_lock:
                enabled = self._config.enabled
                interval = float(self._config.poll_interval_seconds)
            wait_seconds = interval
            if enabled:
                res = self.export_once(allow_startup_grace=True)
                if res.get("startup_deferred"):
                    wait_seconds = min(0.5, interval)
            self._wake_event.wait(timeout=wait_seconds)
            self._wake_event.clear()

    def export_once(self, *, allow_startup_grace: bool = False) -> dict[str, Any]:
        """Run one single-flight poll-and-export cycle without propagating errors."""
        if not self._export_lock.acquire(blocking=False):
            return self.status_snapshot()
        try:
            with self._state_lock:
                cfg = self._config
                last_ts = self._last_recorded_at
                seen_set = set(self._seen_ids)
            if not cfg.enabled:
                return {"ok": True, "enabled": False, "exported": 0, **self.status_snapshot()}
            if not cfg.collector_endpoint:
                with self._state_lock:
                    self._export_failures += 1
                    self._last_error_code = "collector_unconfigured"
                return {"ok": False, "enabled": True, "exported": 0, **self.status_snapshot()}

            try:
                raw_rows = fetch_request_journal(since_ms=last_ts, limit=200)
            except JournalQueryError as exc:
                if allow_startup_grace and exc.code == "platform_unreachable" and self._in_startup_grace():
                    _LOGGER.info("otlp journal platform warming up, deferring initial poll")
                    return {"ok": True, "enabled": True, "exported": 0, "startup_deferred": True, **self.status_snapshot()}
                _LOGGER.warning("otlp journal fetch failed reason=%s", exc.code)
                with self._state_lock:
                    self._export_failures += 1
                    self._last_error_code = exc.code
                return {"ok": False, "enabled": True, "exported": 0, **self.status_snapshot()}

            with self._state_lock:
                self._platform_ready = True

            pending: list[dict[str, Any]] = []
            for row in raw_rows:
                if row.get("route_id") == _SELF_JOURNAL_ROUTE:
                    continue
                rec_at = row.get("recorded_at")
                req_id = str(row.get("request_id") or "")
                if not isinstance(rec_at, int) or rec_at < last_ts:
                    continue
                if rec_at == last_ts and req_id in seen_set:
                    continue
                pending.append(row)

            if not pending:
                return {"ok": True, "enabled": True, "exported": 0, **self.status_snapshot()}

            pending.sort(key=lambda item: (int(item.get("recorded_at") or 0), str(item.get("request_id") or "")))
            otlp_doc = build_otlp_payload(
                pending,
                service_name=cfg.service_name,
                plugin_version=self._plugin_version,
            )
            ok, err_code = send_otlp_traces(
                cfg.collector_endpoint,
                otlp_doc,
                auth_header_name=cfg.auth_header_name,
                auth_header_value=cfg.auth_header_value,
            )
            if not ok:
                _LOGGER.warning("otlp trace export failed reason=%s batch=%d", err_code, len(pending))
                with self._state_lock:
                    self._export_failures += 1
                    self._last_error_code = err_code
                return {"ok": False, "enabled": True, "exported": 0, **self.status_snapshot()}

            newest_ts = last_ts
            newest_ids = list(seen_set)
            for row in pending:
                ts = int(row.get("recorded_at") or 0)
                req_id = str(row.get("request_id") or "")
                if ts > newest_ts:
                    newest_ts = ts
                    newest_ids = [req_id] if req_id else []
                elif ts == newest_ts and req_id and req_id not in newest_ids:
                    newest_ids.append(req_id)

            self._persist_cursor(newest_ts, newest_ids)
            with self._state_lock:
                self._last_recorded_at = newest_ts
                self._seen_ids = newest_ids[-_MAX_SEEN_IDS:]
                self._exported_spans += len(pending)
                self._last_export_at = _now_ms()
                self._last_error_code = None
            return {"ok": True, "enabled": True, "exported": len(pending), **self.status_snapshot()}
        finally:
            self._export_lock.release()

    def status_snapshot(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "enabled": self._config.enabled,
                "config": self._config.safe_summary(),
                "config_reloaded": self._config_reloaded,
                "exported_spans": self._exported_spans,
                "export_failures": self._export_failures,
                "last_export_at": self._last_export_at,
                "last_error_code": self._last_error_code,
            }

    def internal_health(self) -> dict[str, Any]:
        snap = self.status_snapshot()
        failures = int(snap["export_failures"])
        spans = int(snap["exported_spans"])
        fail_counter: dict[str, Any] = {
            "key": "export_failures",
            "label": "Export failures",
            "count": failures,
            "tone": "warn" if failures > 0 else "neutral",
        }
        if snap["last_error_code"]:
            fail_counter["note"] = str(snap["last_error_code"])
        return {
            "ok": True,
            "status": "healthy",
            "self_reported_counters": [
                {
                    "key": "exported_spans",
                    "label": "Exported spans",
                    "count": spans,
                    "tone": "good" if spans > 0 else "neutral",
                },
                fail_counter,
            ],
        }
