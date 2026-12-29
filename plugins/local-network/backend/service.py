"""Service facade composing throughput, connectivity probe, and per-app tracking."""

from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import threading
import time
from typing import Any, Callable

from .command_runner import CommandRunner
from .connectivity_probe import NET_PROBE_TARGETS, probe_one
from .geoip import GeoIpLookup
from .interface_counters import default_iface, iface_counters
from .net_apps import NET_APPS_REGION_LEGEND, NetAppsTracker
from .storage import NetworkStateStore

_LOG = logging.getLogger("local_network.service")

NET_INTERVAL = 5
NET_WINDOW_SECONDS = 600
NET_POINTS = NET_WINDOW_SECONDS // NET_INTERVAL
APPS_INTERVAL = 15
MIN_SAMPLE_GAP = 1.0
# The host kills a stopping plugin after about two seconds.
STOP_WAIT_SECONDS = 0.5


class NetworkRuntimeService:
    """Thread-safe local-network service backed by stdlib probes and JSON storage."""

    def __init__(
        self,
        *,
        data_dir: Path,
        config_dir: Path,
        plugin_version: str = "0.1.0",
        runner: CommandRunner | None = None,
    ) -> None:
        self._data_dir = Path(data_dir).resolve()
        self._config_dir = Path(config_dir).resolve()
        self._plugin_version = plugin_version
        self._runner = runner or CommandRunner()
        self._store = NetworkStateStore(self._data_dir)
        self._geoip = GeoIpLookup()
        self._apps = NetAppsTracker(self._runner, self._geoip)
        self._lock = threading.Lock()
        self._sample_lock = threading.Lock()
        self._apps_lock = threading.Lock()
        self._stop = threading.Event()
        self._samplers: list[threading.Thread] = []
        self._sampled_at = float("-inf")
        self._series: deque[dict[str, Any]] = deque(maxlen=NET_POINTS)
        self._iface: str | None = None
        self._error: str | None = "local-network.sampling_pending"
        self._prev: tuple[str, float, int, int] | None = None
        self._last_probe: dict[str, Any] = {"ts": 0.0, "latency_ms": None, "ok": None, "total": None}
        latest = self._store.latest_probe()
        if latest and latest.get("ts"):
            self._last_probe = {
                "ts": float(latest["ts"]),
                "latency_ms": latest.get("latency_ms"),
                "ok": latest.get("ok"),
                "total": latest.get("total"),
            }
        today = time.strftime("%Y-%m-%d", time.localtime())
        self._apps.restore(self._store.app_rows_for_day(today))
        self._config_summary: dict[str, Any] = {}
        self.reload_config()

    def reload_config(self) -> dict[str, Any]:
        cfg_path = self._config_dir / "config.json"
        values: dict[str, Any] = {}
        if cfg_path.is_file():
            try:
                loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    values = loaded
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                _LOG.warning("local_network.config.invalid_json")
        cidrs = self._apps.configure_proxy_cidrs(values.get("proxy_cidrs"))
        self._geoip.configure(values.get("geoip_mmdb_path"))
        self._config_summary = {
            "proxy_cidrs": cidrs,
            "geoip_configured": bool(str(values.get("geoip_mmdb_path") or "").strip()),
        }
        return dict(self._config_summary)

    def start_sampling(self) -> None:
        if self._samplers:
            return
        # A per-app round blocks for seconds, so it must not share the throughput cadence.
        for name, interval, task in (
            ("throughput", NET_INTERVAL, self.sample_once),
            ("apps", APPS_INTERVAL, self.sample_apps),
        ):
            thread = threading.Thread(
                target=self._sample_loop, args=(interval, task), name=f"local-network-{name}", daemon=True
            )
            thread.start()
            self._samplers.append(thread)

    def close(self) -> None:
        self._stop.set()
        self._store.flush()
        deadline = time.monotonic() + STOP_WAIT_SECONDS
        for thread in self._samplers:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        self._store.flush()

    def _sample_loop(self, interval: float, task: Callable[[], None]) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                task()
            except Exception as exc:  # noqa: BLE001 the sampler must outlive one bad round
                _LOG.warning("local_network.sampler_failed error_type=%s", type(exc).__name__)
            self._stop.wait(max(0.5, interval - (time.monotonic() - started)))

    def sample_apps(self) -> None:
        with self._apps_lock:
            self._store.add_app_traffic(self._apps.tick())

    def sample_once(self) -> None:
        with self._sample_lock:
            # A manual refresh right after a scheduled sample would yield a meaningless rate.
            if self._samplers and time.monotonic() - self._sampled_at < MIN_SAMPLE_GAP:
                return
            self._sample()
            self._sampled_at = time.monotonic()

    def _sample(self) -> None:
        now = time.time()
        mono = time.monotonic()
        try:
            iface = default_iface(self._runner)
            counters = iface_counters(self._runner, iface) if iface else None
            err = (
                "local-network.interface_unavailable"
                if not iface
                else "local-network.counters_unavailable"
                if not counters
                else None
            )
            sample_point: dict[str, Any] | None = None
            with self._lock:
                prev = self._prev
                if prev and iface and prev[0] != iface:
                    prev = None
                    self._series.clear()
                if err is None and counters is not None and iface is not None:
                    if prev is not None and mono > prev[1]:
                        dt = mono - prev[1]
                        down = max(0, counters[0] - prev[2]) * 8 / 1000.0 / dt
                        up = max(0, counters[1] - prev[3]) * 8 / 1000.0 / dt
                        sample_point = {
                            "ts": round(now, 3),
                            "down_kbps": round(down, 1),
                            "up_kbps": round(up, 1),
                        }
                    else:
                        sample_point = {"ts": round(now, 3), "down_kbps": 0.0, "up_kbps": 0.0}
                    self._series.append(sample_point)
                    self._prev = (iface, mono, counters[0], counters[1])
                else:
                    self._prev = None
                self._iface = iface
                self._error = err
            if sample_point is not None:
                self._store.append_sample(
                    sample_point["ts"], iface, sample_point["down_kbps"], sample_point["up_kbps"]
                )
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("local_network.sample_failed error_type=%s", type(exc).__name__)
            with self._lock:
                self._error = "local-network.sampling_failed"
                self._prev = None

    def network(self, *, refresh: bool = False) -> dict[str, Any]:
        if refresh:
            self.sample_once()
        with self._lock:
            series = list(self._series)
            iface = self._iface
            err = self._error
            last_probe = dict(self._last_probe)
        if err and not series:
            return {
                "interface": iface,
                "interval": NET_INTERVAL,
                "window_seconds": NET_WINDOW_SECONDS,
                "error": err,
                "series": [],
                "samples": 0,
                "current": {"down_kbps": None, "up_kbps": None},
                "peak_down_kbps": None,
                "peak_up_kbps": None,
                "avg_down_kbps": None,
                "avg_up_kbps": None,
            }
        downs = [float(p["down_kbps"]) for p in series]
        ups = [float(p["up_kbps"]) for p in series]
        return {
            "interface": iface,
            "interval": NET_INTERVAL,
            "window_seconds": NET_WINDOW_SECONDS,
            "error": err,
            "current": {
                "down_kbps": downs[-1] if downs else None,
                "up_kbps": ups[-1] if ups else None,
            },
            "series": series,
            "peak_down_kbps": round(max(downs), 1) if downs else None,
            "peak_up_kbps": round(max(ups), 1) if ups else None,
            "avg_down_kbps": round(sum(downs) / len(downs), 1) if downs else None,
            "avg_up_kbps": round(sum(ups) / len(ups), 1) if ups else None,
            "samples": len(series),
            "latency_ms": last_probe["latency_ms"],
            "probe_age_sec": round(time.time() - last_probe["ts"]) if last_probe["ts"] else None,
            "probe_ok": last_probe["ok"],
            "probe_total": last_probe["total"],
        }

    def probe(self) -> dict[str, Any]:
        with ThreadPoolExecutor(max_workers=len(NET_PROBE_TARGETS)) as pool:
            targets = list(pool.map(lambda target: probe_one(self._runner, target), NET_PROBE_TARGETS))
        checked_at = time.time()
        self._store.record_probes(checked_at, targets)
        ok_lats = [int(t["ms"]) for t in targets if t.get("ok") and isinstance(t.get("ms"), (int, float))]
        latency_ms = round(sorted(ok_lats)[len(ok_lats) // 2]) if ok_lats else None
        with self._lock:
            self._last_probe = {
                "ts": checked_at,
                "latency_ms": latency_ms,
                "ok": len(ok_lats),
                "total": len(targets),
            }
        return {"targets": targets, "checked_at": checked_at}

    def apps(self, *, refresh: bool = False) -> dict[str, Any]:
        if refresh:
            self.sample_apps()
        return self._apps.snapshot()

    def apps_history(self, *, days: int = 7) -> dict[str, Any]:
        result = self._store.app_history(days=days)
        result["legend"] = NET_APPS_REGION_LEGEND
        return result

    def history_network(self, *, hours: int = 24) -> dict[str, Any]:
        return self._store.history_network(hours=hours)

    def internal_health(self) -> dict[str, Any]:
        with self._lock:
            samples_count = len(self._series)
            iface = self._iface
            err = self._error
        return {
            "ok": True,
            "status": "ready",
            "plugin_id": "local-network",
            "version": self._plugin_version,
            "interface": iface,
            "samples": samples_count,
            "degraded_reason": err,
        }
