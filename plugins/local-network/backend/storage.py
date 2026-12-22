"""Pure-stdlib JSON persistence strictly confined to PLUGIN_DATA_DIR."""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time
from typing import Any

MAX_SAMPLES = 2880
MAX_PROBES = 240
RETENTION_DAYS = 14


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


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return default


class NetworkStateStore:
    """Thread-safe JSON file store for network samples, probes, and daily app flows."""

    def __init__(self, data_dir: Path) -> None:
        self._state_dir = Path(data_dir).resolve() / "state"
        self._samples_path = self._state_dir / "samples.json"
        self._probes_path = self._state_dir / "probes.json"
        self._apps_path = self._state_dir / "app_flows.json"
        self._lock = threading.Lock()
        self._state_dir.mkdir(parents=True, exist_ok=True)

    def append_sample(self, ts: float, iface: str | None, down_kbps: float, up_kbps: float) -> None:
        with self._lock:
            rows = _read_json(self._samples_path, [])
            if not isinstance(rows, list):
                rows = []
            rows.append(
                {
                    "ts": round(float(ts), 3),
                    "iface": iface,
                    "down_kbps": round(float(down_kbps), 1),
                    "up_kbps": round(float(up_kbps), 1),
                }
            )
            if len(rows) > MAX_SAMPLES:
                rows = rows[-MAX_SAMPLES:]
            _atomic_write_json(self._samples_path, rows)

    def history_network(self, *, hours: int = 24) -> dict[str, Any]:
        bounded_hours = max(1, min(168, int(hours)))
        cutoff = time.time() - bounded_hours * 3600
        with self._lock:
            rows = _read_json(self._samples_path, [])
        if not isinstance(rows, list):
            rows = []
        filtered = [r for r in rows if isinstance(r, dict) and float(r.get("ts") or 0) >= cutoff]
        return {
            "hours": bounded_hours,
            "samples": filtered,
            "count": len(filtered),
            "db": True,
        }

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
        with self._lock:
            rows = _read_json(self._probes_path, [])
            if not isinstance(rows, list):
                rows = []
            rows.append(entry)
            if len(rows) > MAX_PROBES:
                rows = rows[-MAX_PROBES:]
            _atomic_write_json(self._probes_path, rows)

    def latest_probe(self) -> dict[str, Any] | None:
        with self._lock:
            rows = _read_json(self._probes_path, [])
        if not isinstance(rows, list) or not rows:
            return None
        last = rows[-1]
        return dict(last) if isinstance(last, dict) else None

    def add_app_traffic(self, deltas: list[dict[str, Any]]) -> None:
        if not deltas:
            return
        now = time.time()
        cutoff_day = time.strftime("%Y-%m-%d", time.localtime(now - RETENTION_DAYS * 86400))
        with self._lock:
            stored = _read_json(self._apps_path, {})
            if not isinstance(stored, dict):
                stored = {}
            for row in deltas:
                day = str(row.get("day") or "")
                app = str(row.get("app") or "")
                link = str(row.get("link") or "other")
                region = str(row.get("region") or "")
                if not day or not app:
                    continue
                key = f"{day}|{app}|{link}|{region}"
                existing = stored.get(key)
                if not isinstance(existing, dict):
                    stored[key] = {
                        "day": day,
                        "app": app,
                        "link": link,
                        "region": region,
                        "product": row.get("product"),
                        "bytes_in": int(row.get("bytes_in") or 0),
                        "bytes_out": int(row.get("bytes_out") or 0),
                        "ifaces": str(row.get("ifaces") or ""),
                        "updated_at": round(now, 3),
                    }
                else:
                    existing["bytes_in"] = int(existing.get("bytes_in") or 0) + int(row.get("bytes_in") or 0)
                    existing["bytes_out"] = int(existing.get("bytes_out") or 0) + int(row.get("bytes_out") or 0)
                    if row.get("ifaces"):
                        existing["ifaces"] = str(row["ifaces"])
                    existing["updated_at"] = round(now, 3)
            pruned = {
                k: v
                for k, v in stored.items()
                if isinstance(v, dict) and str(v.get("day") or "") >= cutoff_day
            }
            _atomic_write_json(self._apps_path, pruned)

    def app_rows_for_day(self, day: str) -> list[dict[str, Any]]:
        with self._lock:
            stored = _read_json(self._apps_path, {})
        if not isinstance(stored, dict):
            return []
        return [
            dict(v)
            for v in stored.values()
            if isinstance(v, dict) and str(v.get("day") or "") == day
        ]

    def app_history(self, *, days: int = 7) -> dict[str, Any]:
        bounded_days = max(1, min(90, int(days)))
        since_day = time.strftime("%Y-%m-%d", time.localtime(time.time() - (bounded_days - 1) * 86400))
        with self._lock:
            stored = _read_json(self._apps_path, {})
        if not isinstance(stored, dict):
            stored = {}
        day_totals: dict[str, dict[str, int]] = {}
        app_totals: dict[str, dict[str, Any]] = {}
        for row in stored.values():
            if not isinstance(row, dict):
                continue
            day = str(row.get("day") or "")
            if day < since_day:
                continue
            link = str(row.get("link") or "other")
            bi = int(row.get("bytes_in") or 0)
            bo = int(row.get("bytes_out") or 0)
            dt = day_totals.setdefault(day, {"wan_in": 0, "wan_out": 0, "proxy_in": 0, "proxy_out": 0})
            if link == "wan":
                dt["wan_in"] += bi
                dt["wan_out"] += bo
            elif link == "proxy":
                dt["proxy_in"] += bi
                dt["proxy_out"] += bo
            app = str(row.get("app") or "?")
            at = app_totals.setdefault(
                app,
                {
                    "app": app,
                    "product": row.get("product"),
                    "wan_in": 0,
                    "wan_out": 0,
                    "proxy_in": 0,
                    "proxy_out": 0,
                    "days": set(),
                },
            )
            at["days"].add(day)
            if link == "wan":
                at["wan_in"] += bi
                at["wan_out"] += bo
            elif link == "proxy":
                at["proxy_in"] += bi
                at["proxy_out"] += bo
        days_list = [{"day": day, **vals} for day, vals in sorted(day_totals.items())]
        apps_list = [
            {
                "app": item["app"],
                "product": item["product"],
                "wan_in": item["wan_in"],
                "wan_out": item["wan_out"],
                "wan_total": item["wan_in"] + item["wan_out"],
                "proxy_in": item["proxy_in"],
                "proxy_out": item["proxy_out"],
                "proxy_total": item["proxy_in"] + item["proxy_out"],
                "days": len(item["days"]),
            }
            for item in app_totals.values()
        ]
        apps_list.sort(key=lambda r: (r["wan_total"] + r["proxy_total"], r["wan_total"]), reverse=True)
        return {
            "days": bounded_days,
            "since": since_day,
            "daily": days_list,
            "apps": apps_list,
            "legend": {},
            "db": True,
        }
