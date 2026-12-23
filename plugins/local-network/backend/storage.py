"""Pure-stdlib JSON persistence strictly confined to PLUGIN_DATA_DIR."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any

from .history import RETENTION_DAYS, SampleHistory, bucket_seconds

_LOG = logging.getLogger("local_network.storage")

MAX_PROBES = 2000
MAX_APP_ROWS = 20000
MAX_PROBE_FAILURES = 20
APP_FLUSH_SECONDS = 300.0


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with open(tmp_path, "w", encoding="utf-8") as handle:
        handle.write(encoded)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, path)


def _read_json(path: Path, expected: type) -> Any:
    """Load a state file; an unreadable one is set aside instead of being overwritten."""
    if not path.is_file():
        return expected()
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, expected):
            return value
    except (OSError, ValueError, RecursionError):
        pass
    _LOG.warning("local_network.storage.corrupt file=%s", path.name)
    try:
        os.replace(path, path.with_suffix(path.suffix + ".corrupt"))
    except OSError:
        pass
    return expected()


def _number(value: Any) -> float:
    return value if isinstance(value, (int, float)) else 0


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


class NetworkStateStore:
    """Thread-safe file store for throughput history, probes, and daily app flows."""

    def __init__(self, data_dir: Path) -> None:
        self._state_dir = Path(data_dir).resolve() / "state"
        self._probes_path = self._state_dir / "probes.json"
        self._apps_path = self._state_dir / "app_flows.json"
        self._lock = threading.Lock()
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self.samples = SampleHistory(self._state_dir)
        self._probes = [row for row in _read_json(self._probes_path, list) if isinstance(row, dict)]
        self._apps = {
            key: row for key, row in _read_json(self._apps_path, dict).items() if isinstance(row, dict)
        }
        self._apps_dirty = False
        self._apps_written = time.monotonic()

    def append_sample(self, ts: float, iface: str | None, down_kbps: float, up_kbps: float) -> None:
        self.samples.add(float(ts), iface, float(down_kbps), float(up_kbps))

    def flush(self) -> None:
        self.samples.flush()
        with self._lock:
            self._write_apps()

    def history_network(self, *, hours: int = 24) -> dict[str, Any]:
        result = self.samples.query(hours)
        since = result["from_ts"]
        bucket = bucket_seconds(result["hours"])
        with self._lock:
            runs = [run for run in self._probes if _number(run.get("ts")) >= since]
        rows = [
            (float(run["ts"]), target)
            for run in runs
            for target in (run.get("targets") or [])
            if isinstance(target, dict)
        ]
        latencies = [
            (ts, float(target["ms"]))
            for ts, target in rows
            if target.get("ok") and isinstance(target.get("ms"), (int, float))
        ]
        buckets: dict[int, list[float]] = {}
        for ts, ms in latencies:
            buckets.setdefault(int(ts // bucket) * bucket, []).append(ms)
        values = [ms for _ts, ms in latencies]
        mean = sum(values) / len(values) if values else None
        failures = sorted((row for row in rows if not row[1].get("ok")), key=lambda row: -row[0])
        result.update(
            {
                "probe_total": len(rows),
                "probe_fail_total": len(failures),
                "probe_failures": [
                    {
                        "ts": ts,
                        "target": target.get("name"),
                        "url": target.get("url"),
                        "ms": target.get("ms"),
                        "http_status": target.get("http_status"),
                        "error": target.get("error"),
                    }
                    for ts, target in failures[:MAX_PROBE_FAILURES]
                ],
                "latency_points": [
                    {"ts": ts, "ms_avg": round(sum(v) / len(v)), "ms_peak": round(max(v)), "n": len(v)}
                    for ts, v in sorted(buckets.items())
                ],
                "latency_avg_ms": None if mean is None else round(mean),
                "latency_min_ms": round(min(values)) if values else None,
                "latency_max_ms": round(max(values)) if values else None,
                "latency_jitter_ms": None
                if mean is None
                else round(sum(abs(v - mean) for v in values) / len(values), 1),
                "latency_samples": len(values),
                "db": True,
            }
        )
        return result

    def record_probes(self, checked_at: float, targets: list[dict[str, Any]]) -> None:
        ok_lats = [int(t["ms"]) for t in targets if t.get("ok") and isinstance(t.get("ms"), (int, float))]
        latency_ms = round(sorted(ok_lats)[len(ok_lats) // 2]) if ok_lats else None
        entry = {
            "ts": round(float(checked_at), 3),
            "latency_ms": latency_ms,
            "ok": len(ok_lats),
            "total": len(targets),
            "targets": targets,
        }
        cutoff = float(checked_at) - RETENTION_DAYS * 86400
        with self._lock:
            kept = [row for row in self._probes if _number(row.get("ts")) >= cutoff]
            self._probes = [*kept, entry][-MAX_PROBES:]
            _atomic_write_json(self._probes_path, self._probes)

    def latest_probe(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._probes[-1]) if self._probes else None

    def add_app_traffic(self, deltas: list[dict[str, Any]]) -> None:
        if not deltas:
            return
        now = time.time()
        with self._lock:
            for row in deltas:
                day = str(row.get("day") or "")
                app = str(row.get("app") or "")
                link = str(row.get("link") or "other")
                region = str(row.get("region") or "")
                if not day or not app:
                    continue
                key = f"{day}|{app}|{link}|{region}"
                held = self._apps.get(key)
                if held is None:
                    held = self._apps[key] = {
                        "day": day,
                        "app": app,
                        "link": link,
                        "region": region,
                        "product": row.get("product"),
                        "bytes_in": 0,
                        "bytes_out": 0,
                        "ifaces": "",
                    }
                held["bytes_in"] = int(_number(held.get("bytes_in"))) + int(row.get("bytes_in") or 0)
                held["bytes_out"] = int(_number(held.get("bytes_out"))) + int(row.get("bytes_out") or 0)
                if row.get("ifaces"):
                    held["ifaces"] = str(row["ifaces"])
                held["updated_at"] = round(now, 3)
            self._apps_dirty = True
            # Sampling runs every few seconds; rewriting the file that often would wear the disk.
            if time.monotonic() - self._apps_written >= APP_FLUSH_SECONDS:
                self._write_apps()

    def _write_apps(self) -> None:
        if not self._apps_dirty:
            return
        cutoff_day = _day(time.time() - (RETENTION_DAYS - 1) * 86400)
        rows = sorted(
            (
                (key, row)
                for key, row in self._apps.items()
                if str(row.get("day") or "") >= cutoff_day
            ),
            key=lambda item: (str(item[1].get("day")), _number(item[1].get("bytes_in")) + _number(item[1].get("bytes_out"))),
        )
        self._apps = dict(rows[-MAX_APP_ROWS:])
        _atomic_write_json(self._apps_path, self._apps)
        self._apps_dirty = False
        self._apps_written = time.monotonic()

    def app_rows_for_day(self, day: str) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._apps.values() if str(row.get("day") or "") == day]

    def app_history(self, *, days: int = 7) -> dict[str, Any]:
        bounded = max(1, min(RETENTION_DAYS, int(days)))
        now = time.time()
        today = _day(now)
        first_wanted = _day(now - (bounded - 1) * 86400)
        with self._lock:
            rows = [dict(row) for row in self._apps.values() if str(row.get("day") or "") >= first_wanted]
        day_totals: dict[str, dict[str, Any]] = {}
        app_totals: dict[str, dict[str, Any]] = {}
        for row in rows:
            day = str(row["day"])
            link = str(row.get("link") or "other")
            received = int(_number(row.get("bytes_in")))
            sent = int(_number(row.get("bytes_out")))
            entry = day_totals.setdefault(
                day,
                {"day": day, "wan_in": 0, "wan_out": 0, "proxy_in": 0, "proxy_out": 0, "cn": 0, "ov": 0, "unknown": 0},
            )
            app = str(row.get("app") or "?")
            total = app_totals.setdefault(
                app,
                {"app": app, "product": row.get("product"), "wan_total": 0, "proxy_in": 0, "proxy_out": 0, "days": set()},
            )
            total["days"].add(day)
            if link == "wan":
                entry["wan_in"] += received
                entry["wan_out"] += sent
                region = str(row.get("region") or "").lower()
                entry["cn" if region == "cn" else "ov" if region else "unknown"] += received + sent
                total["wan_total"] += received + sent
            elif link == "proxy":
                entry["proxy_in"] += received
                entry["proxy_out"] += sent
                total["proxy_in"] += received
                total["proxy_out"] += sent
        first_day = min(day_totals, default=today)
        day_list = []
        # Days before collection started are left out rather than reported as zero.
        for _day_key, entry in sorted(day_totals.items()):
            entry["wan_total"] = entry["wan_in"] + entry["wan_out"]
            entry["proxy_total"] = entry["proxy_in"] + entry["proxy_out"]
            day_list.append(entry)
        apps = [
            {**item, "proxy_total": item["proxy_in"] + item["proxy_out"], "days": len(item["days"])}
            for item in app_totals.values()
        ]
        apps.sort(key=lambda r: (r["wan_total"] + r["proxy_total"], r["wan_total"]), reverse=True)
        return {"days": day_list, "apps": apps, "since": first_day, "until": today, "error": None, "db": True}
