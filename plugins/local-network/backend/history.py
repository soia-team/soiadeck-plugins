"""Throughput history: recent raw samples in memory, minute rollups in daily append-only files."""

from __future__ import annotations

from collections import deque
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable, Iterable

_LOG = logging.getLogger("local_network.history")

RETENTION_DAYS = 14
MAX_HOURS = 168
MAX_POINTS = 500
MIN_BUCKET_ABOVE_2H = 60
BUCKET_LADDER = (5, 10, 15, 30, 60, 120, 180, 300, 600, 900, 1800, 3600, 7200, 21600)
RECENT_POINTS = 1440
# One day of one interface is about 90 KB; the cap only matters if something misbehaves.
MAX_DAY_FILE_BYTES = 1_000_000


def bucket_seconds(hours: int) -> int:
    span = max(60, hours * 3600)
    floor = MIN_BUCKET_ABOVE_2H if span > 7200 else 0
    for candidate in BUCKET_LADDER:
        if candidate >= floor and span / candidate <= MAX_POINTS:
            return candidate
    return BUCKET_LADDER[-1]


def _day_of(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _merge(table: dict, key: tuple[int, str], row: Iterable[float]) -> None:
    count, down_sum, down_peak, up_sum, up_peak = row
    held = table.get(key)
    if held is None:
        table[key] = [count, down_sum, down_peak, up_sum, up_peak]
        return
    held[0] += count
    held[1] += down_sum
    held[2] = max(held[2], down_peak)
    held[3] += up_sum
    held[4] = max(held[4], up_peak)


class SampleHistory:
    """Thread-safe store for throughput samples with bounded retention."""

    def __init__(self, state_dir: Path, clock: Callable[[], float] = time.time) -> None:
        self._dir = Path(state_dir) / "history"
        self._legacy_path = Path(state_dir) / "samples.json"
        self._clock = clock
        self._lock = threading.Lock()
        self._minutes: dict[tuple[int, str], list[float]] = {}
        self._open: dict[tuple[int, str], list[float]] = {}
        self._recent: deque[tuple[float, str, float, float]] = deque(maxlen=RECENT_POINTS)
        self._purged_day = ""
        self._capped_day = ""
        self._dir.mkdir(parents=True, exist_ok=True)
        self._load()
        self._load_legacy()
        self._purge(clock())

    def _load(self) -> None:
        for path in sorted(self._dir.glob("minute-*.jsonl")):
            try:
                with open(path, "rb") as handle:
                    payload = handle.read(MAX_DAY_FILE_BYTES + 1024)
            except OSError:
                _LOG.warning("local_network.history.unreadable file=%s", path.name)
                continue
            skipped = 0
            for line in payload.splitlines():
                try:
                    ts, iface, count, down_sum, down_peak, up_sum, up_peak = json.loads(line)
                    values = [int(count), float(down_sum), float(down_peak), float(up_sum), float(up_peak)]
                    _merge(self._minutes, (int(ts), str(iface)), values)
                except (ValueError, TypeError, OverflowError, RecursionError):
                    skipped += 1
            if skipped:
                _LOG.warning("local_network.history.bad_lines file=%s count=%d", path.name, skipped)

    def _load_legacy(self) -> None:
        """Read the flat sample list written by 0.1.0; it is never rewritten."""
        if not self._legacy_path.is_file():
            return
        try:
            rows = json.loads(self._legacy_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            _LOG.warning("local_network.history.legacy_unreadable")
            return
        newest = 0.0
        for row in rows if isinstance(rows, list) else []:
            try:
                ts = float(row["ts"])
                down, up = float(row["down_kbps"]), float(row["up_kbps"])
                key = (int(ts // 60) * 60, str(row.get("iface") or "-"))
            except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                continue
            newest = max(newest, ts)
            _merge(self._minutes, key, (1, down, down, up, up))
        if newest < self._clock() - RETENTION_DAYS * 86400:
            self._legacy_path.unlink(missing_ok=True)

    def _purge(self, now: float) -> None:
        today = _day_of(now)
        if today == self._purged_day:
            return
        self._purged_day = today
        cutoff = now - RETENTION_DAYS * 86400
        cutoff_day = _day_of(cutoff)
        for path in self._dir.glob("minute-*.jsonl"):
            if path.stem.removeprefix("minute-") < cutoff_day:
                path.unlink(missing_ok=True)
        for key in [key for key in self._minutes if key[0] < cutoff]:
            del self._minutes[key]

    def add(self, ts: float, iface: str | None, down_kbps: float, up_kbps: float) -> None:
        name = iface or "-"
        minute = int(ts // 60) * 60
        with self._lock:
            self._write_open(before=minute)
            self._recent.append((ts, name, down_kbps, up_kbps))
            _merge(self._open, (minute, name), (1, down_kbps, down_kbps, up_kbps, up_kbps))
            self._purge(ts)

    def flush(self) -> None:
        with self._lock:
            self._write_open(before=None)

    def _write_open(self, *, before: int | None) -> None:
        keys = sorted(key for key in self._open if before is None or key[0] < before)
        for key in keys:
            values = self._open.pop(key)
            _merge(self._minutes, key, values)
            row = [key[0], key[1], values[0], *(round(value, 1) for value in values[1:])]
            self._append(self._dir / f"minute-{_day_of(key[0])}.jsonl", json.dumps(row, separators=(",", ":")))

    def _append(self, path: Path, line: str) -> None:
        try:
            fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "rb+") as handle:
                size = handle.seek(0, os.SEEK_END)
                if size >= MAX_DAY_FILE_BYTES:
                    today = _day_of(self._clock())
                    if today != self._capped_day:
                        self._capped_day = today
                        _LOG.warning("local_network.history.file_full file=%s", path.name)
                    return
                prefix = b""
                if size:
                    handle.seek(size - 1)
                    # A write cut short by power loss must not swallow the next row.
                    if handle.read(1) != b"\n":
                        prefix = b"\n"
                handle.write(prefix + line.encode("utf-8") + b"\n")
        except OSError as exc:
            _LOG.warning("local_network.history.write_failed error_type=%s", type(exc).__name__)

    def _rows(self, since: float, bucket: int) -> list[tuple[float, str, list[float]]]:
        """Return rows newer than `since`; raw samples replace rollups where memory holds them."""
        raw_from = None
        if bucket < 60 and self._recent:
            raw_from = int(self._recent[0][0] // 60) * 60
        merged: dict[tuple[int, str], list[float]] = {}
        for table in (self._minutes, self._open):
            for key, values in table.items():
                if key[0] >= since - 59 and (raw_from is None or key[0] < raw_from):
                    _merge(merged, key, values)
        rows = [(float(max(key[0], since)), key[1], values) for key, values in merged.items()]
        if raw_from is not None:
            rows += [
                (ts, iface, [1, down, down, up, up])
                for ts, iface, down, up in self._recent
                if ts >= since and ts >= raw_from
            ]
        return rows

    def query(self, hours: int) -> dict[str, Any]:
        now = self._clock()
        hours = max(1, min(MAX_HOURS, int(hours)))
        since = now - hours * 3600
        bucket = bucket_seconds(hours)
        with self._lock:
            rows = self._rows(since, bucket)
            retained = [key[0] for table in (self._minutes, self._open) for key in table]
        buckets: dict[tuple[int, str], list[float]] = {}
        ifaces: dict[str, dict[str, Any]] = {}
        total: dict[tuple[int, str], list[float]] = {}
        for ts, iface, values in rows:
            _merge(buckets, (int(ts // bucket) * bucket, ""), values)
            _merge(total, (0, ""), values)
            seen = ifaces.setdefault(iface, {"iface": iface, "samples": 0, "first_ts": ts, "last_ts": ts})
            seen["samples"] += values[0]
            seen["first_ts"] = min(seen["first_ts"], ts)
            seen["last_ts"] = max(seen["last_ts"], ts)
        points = [
            {
                "ts": key[0],
                "down_avg": round(v[1] / v[0], 1),
                "down_peak": round(v[2], 1),
                "up_avg": round(v[3] / v[0], 1),
                "up_peak": round(v[4], 1),
                "n": v[0],
            }
            for key, v in sorted(buckets.items())
            if v[0] > 0
        ]
        whole = total.get((0, ""))
        return {
            "hours": hours,
            "bucket_seconds": bucket,
            "from_ts": int(since),
            "to_ts": int(now),
            "points": points,
            "samples": whole[0] if whole else 0,
            "oldest_ts": int(min(row[0] for row in rows)) if rows else None,
            "collected_since": min(retained) if retained else None,
            "peak_down_kbps": round(whole[2], 1) if whole else None,
            "avg_down_kbps": round(whole[1] / whole[0], 1) if whole else None,
            "peak_up_kbps": round(whole[4], 1) if whole else None,
            "avg_up_kbps": round(whole[3] / whole[0], 1) if whole else None,
            "interfaces": sorted(ifaces.values(), key=lambda row: -row["samples"]),
            "retention_days": RETENTION_DAYS,
        }
