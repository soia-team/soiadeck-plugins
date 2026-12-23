"""History projections over the plugin database."""

from __future__ import annotations

import time

from ....messages import say
from ._shared import _guarded, _int, _rows
from .schema import HISTORY_TABLES, HISTORY_TIME_COLUMNS, SAMPLE_RETENTION_DAYS

_MS_PER_SECOND = 1000


def _ceil_seconds(value):
    """Round a Unix-millisecond bound up to the smallest integer second covering it."""
    if value is None:
        return None
    return -(-int(value) // _MS_PER_SECOND)


#


def _day_start(ts: float) -> int:
    lt = time.localtime(ts)
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))


def _prev_day(ts: float) -> int:
    lt = time.localtime(ts)
    noon = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1))
    return _day_start(int(noon) - 26 * 3600)


def _next_day(ts: float) -> int:
    lt = time.localtime(ts)
    noon = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 12, 0, 0, 0, 0, -1))
    return _day_start(int(noon) + 26 * 3600)


def _build_tok_series(tests: list[dict]) -> list[dict]:
    """Extract chronological successful tok/s series from recorded model tests."""
    out = []
    for item in reversed(tests):
        tok_s = item.get("tok_s")
        ts = item.get("ts")
        if not item.get("ok") or tok_s is None or ts is None:
            continue
        out.append(
            {
                "ts": int(ts),
                "tok_s": round(float(tok_s), 1),
                "ttft_ms": item.get("ttft_ms"),
                "latency_ms": item.get("latency_ms"),
                "ok": True,
            }
        )
    return out


class HistoryMixin:
    @_guarded(lambda: {"error": "provider.history.read_unavailable"})
    def model_usage(self, now=None) -> dict:
        """Aggregate per-model run counts and total run seconds across sessions.

        Args:
            now (int | float | None): Override "current time" used to close out
                still-open sessions' duration accounting; defaults to `time.time()`.

        Returns:
            dict: `{"models": [{"model","runs","seconds","last_at"}, ...],
            "total_seconds": int}` ordered by seconds descending; the `_guarded`
            default `{"error": "provider.history.read_unavailable"}` when the store is unavailable.
        """

        def op(repository):
            now_i = int(now or time.time())
            rows = _rows(repository.model_usage((now_i, now_i)))
            return {
                "models": rows,
                "total_seconds": sum(r["seconds"] or 0 for r in rows),
            }

        return self._read(op)

    @staticmethod
    def _bucket_seconds(hours):
        max_points, min_bucket_above_2h = 500, 60
        ladder = (5, 10, 15, 30, 60, 120, 180, 300, 600, 900, 1800, 3600, 7200, 21600)
        span = max(60, int(float(hours) * 3600))
        floor = min_bucket_above_2h if span > 2 * 3600 else 0
        for cand in ladder:
            if cand >= floor and span / cand <= max_points:
                return cand
        return ladder[-1]

    def _model_daily(self, repository, model, days, now):
        slow_test_ms = 3000
        start = _day_start(now)
        for _ in range(int(days) - 1):
            start = _prev_day(start)
        ran = {}
        for r in repository.daily_sessions((now, model, now, start)):
            a, b = int(r["started_at"]), int(r["ended_at"])
            d = _day_start(max(a, start))
            while d <= b and d <= now:
                nxt = _next_day(d)
                ran[d] = ran.get(d, 0) + max(0, min(b, nxt) - max(a, d))
                d = nxt
        agg = {}
        for r in repository.daily_tests((model, start)):
            d = _day_start(int(r["ts"]))
            a = agg.setdefault(d, {"tests": 0, "fail": 0, "slow": 0})
            a["tests"] += 1
            if not r["ok"]:
                a["fail"] += 1
            elif r["ms"] is not None and r["ms"] > slow_test_ms:
                a["slow"] += 1
        out = []
        d = start
        for _ in range(int(days)):
            a = agg.get(d) or {"tests": 0, "fail": 0, "slow": 0}
            ran_s = int(ran.get(d, 0))
            level = (
                "none"
                if not ran_s
                else "bad"
                if a["fail"]
                else "warn"
                if a["slow"]
                else "ok"
                if a["tests"]
                else "untested"
            )
            out.append({"day": d, "ran_s": ran_s, "level": level, **a})
            d = _next_day(d)
        return out

    def _model_events(self, repository, model, limit, now):
        slow_test_ms, gap_restart_s = 3000, 15 * 60
        evs = []
        ss = _rows(repository.event_sessions((model,)))
        for i, cur in enumerate(ss):
            started_at = int(cur["started_at"])
            if cur["ended_at"] is None:
                evs.append(
                    {
                        "ts": started_at,
                        "kind": "start",
                        "level": "ok",
                        **say("name", "event.start"),
                        **say("note", "event.running_for", seconds=max(0, now - started_at)),
                    }
                )
                continue
            nxt = ss[i - 1] if i > 0 else None
            gap = None if nxt is None else int(nxt["started_at"]) - int(cur["ended_at"])
            if gap is not None and 0 <= gap < gap_restart_s:
                evs.append(
                    {
                        "ts": int(cur["ended_at"]),
                        "kind": "restart",
                        "level": "warn",
                        **say("name", "event.restart"),
                        **say("note", "event.interrupted_for", seconds=gap),
                    }
                )
            else:
                dur = int(cur["ended_at"]) - int(cur["started_at"])
                evs.append(
                    {
                        "ts": int(cur["ended_at"]),
                        "kind": "stop",
                        "level": "idle",
                        **say("name", "event.stop"),
                        **say("note", "event.ran_for", seconds=max(0, dur)),
                    }
                )
        ts_rows = _rows(repository.event_tests((model,)))
        run = 0
        for r in ts_rows:
            if not r["ok"]:
                evs.append(
                    {
                        "ts": int(r["ts"]),
                        "kind": "fail",
                        "level": "bad",
                        **say("name", "event.fail"),
                        **(
                            say("note", "event.error", detail=r["error"][:60])
                            if r["error"]
                            else say("note", "event.no_error_text")
                        ),
                    }
                )
                run = 0
                continue
            if r["ms"] is not None and r["ms"] > slow_test_ms:
                run += 1
                if run == 2:
                    evs.append(
                        {
                            "ts": int(r["ts"]),
                            "kind": "slow",
                            "level": "warn",
                            **say("name", "event.slow"),
                            **say("note", "event.slow_first_token", seconds=slow_test_ms // 1000, count=2),
                        }
                    )
            else:
                run = 0
        evs.sort(key=lambda e: e["ts"], reverse=True)
        return [e for e in evs if e["ts"] <= now][: int(limit)]

    @_guarded(lambda: {"error": "provider.history.read_unavailable"})
    def history_model(
        self, model, hours=24, session_limit=20, test_limit=50
    ) -> dict:
        """Build the full per-model history detail view (samples, sessions, tests, daily grid, events).

        Args:
            model (str): Model name to report on.
            hours (float): Lookback window (hours) for the resource-sample series
                and window-runtime aggregate.
            session_limit (int): Max session rows returned, most recent first.
            test_limit (int): Max test rows returned, most recent first.

        Returns:
            dict: `{"model","hours","bucket_seconds","from_ts","to_ts","points",
            "sessions","tests","tok_series","window_runtime_s",
            "test_stats","retention_days","daily","events"}`; the `_guarded` default
            is `{"error": "provider.history.read_unavailable"}` when the store is
            unavailable.
        """
        daily_days = 90

        def op(repository):
            hrs = float(hours)
            bucket = self._bucket_seconds(hrs)
            now = int(time.time())
            t0 = now - max(60, int(hrs * 3600))
            points = _rows(repository.sample_buckets((bucket, bucket, model, t0)))
            for p in points:
                for k in ("rss_avg", "rss_peak", "cpu_avg", "cpu_peak"):
                    p[k] = round(p[k], 1) if p[k] is not None else None
            sessions = _rows(repository.history_sessions((model, int(session_limit))))
            for s in sessions:
                end = s["ended_at"] or now
                s["running"] = s["ended_at"] is None
                s["duration_s"] = max(0, int(end) - int(s["started_at"]))
                s["peak_rss_mb"] = (
                    round(s["peak_rss_mb"], 1) if s["peak_rss_mb"] is not None else None
                )
            runtime = repository.window_runtime((now, now, t0, model, now, t0, now))[0]
            tests = _rows(repository.history_tests((model, int(test_limit))))
            tagg = repository.test_stats((model, t0))
            return {
                "model": model,
                "hours": hrs,
                "bucket_seconds": bucket,
                "from_ts": t0,
                "to_ts": now,
                "points": points,
                "sessions": sessions,
                "tests": tests,
                "tok_series": _build_tok_series(tests),
                "window_runtime_s": int(runtime or 0),
                "test_stats": {
                    "count": tagg[0] or 0,
                    "ok": tagg[1] or 0,
                    "avg_latency_ms": round(tagg[2]) if tagg[2] is not None else None,
                    "avg_tok_s": round(tagg[3], 1) if tagg[3] is not None else None,
                    "avg_ttft_ms": round(tagg[4]) if tagg[4] is not None else None,
                },
                # This field describes the returned resource-sample series;
                # sessions and tests have their own longer retention window.
                "retention_days": SAMPLE_RETENTION_DAYS,
                "daily": self._model_daily(repository, model, daily_days, now),
                "events": self._model_events(repository, model, 6, now),
            }

        return self._read(op)

    @_guarded(dict)
    def models_tok_series(self, names, limit=20) -> dict:
        """Read recent successful-test tokens/sec series per model.

        Args:
            names (Iterable[str]): Model names to include. Falsy/empty input
                returns `{}` without querying.
            limit (int): Max points kept per model (most recent kept, then
                returned oldest-first).

        Returns:
            dict[str, list[dict]]: Model -> list of `{"ts","tok_s"}` points in
            chronological order; the `_guarded` default `{}` when the store is
            unavailable.
        """
        names = [n for n in (names or []) if n]
        if not names:
            return {}

        def op(repository):
            rows = repository.token_series(names)
            out = {}
            for r in rows:
                cur = out.setdefault(r["model"], [])
                if len(cur) < limit:
                    cur.append(
                        {"ts": int(r["ts"]), "tok_s": round(float(r["tok_s"]), 1)}
                    )
            for v in out.values():
                v.reverse()
            return out

        return self._read(op)

    #

    @_guarded(list)
    def running_sessions(self, now=None) -> list:
        """List sessions that have not ended yet, across all models.

        Args:
            now (int | float | None): Override "current time" for the returned
                `duration_s`; defaults to `time.time()`.

        Returns:
            list[dict]: Open session rows (`id`, `model`, `config`, `port`,
            `engine`, `pid`, `started_at`, `peak_rss_mb`, `duration_s`) ordered by
            `started_at`; the `_guarded` default `[]` when the store is unavailable.
        """
        now_i = _int(now) or int(time.time())

        def op(repository):
            rows = _rows(repository.running_sessions())
            for s in rows:
                s["duration_s"] = max(0, now_i - int(s["started_at"]))
                s["peak_rss_mb"] = (
                    round(s["peak_rss_mb"], 1) if s["peak_rss_mb"] is not None else None
                )
            return rows

        return self._read(op)

    @_guarded(lambda: None)
    def last_test_result(self):
        """Read the single most recent test-run result across all models.

        Args:
            None.

        Returns:
            dict | None: `{"ts","model","config","port","ok","latency_ms","ttft_ms",
            "tok_s","completion_tokens","error"}` for the newest row in `t_llm_tests`, or
            None when no test has ever been recorded (or the store is unavailable,
            the `_guarded` default).
        """

        def op(repository):
            row = repository.last_test()
            if not row:
                return None
            out = dict(row)
            out["ok"] = bool(out.get("ok"))
            return out

        return self._read(op)

    @_guarded(dict)
    def latest_tests_by_models(self, names) -> dict:
        """Read the most recent test-run result per model name."""
        wanted = [n for n in (names or []) if n]
        if not wanted:
            return {}

        def op(repository):
            rows = repository.latest_tests_by_models(wanted)
            out = {}
            for row in rows:
                model_name = row.get("model")
                if not model_name or model_name in out:
                    continue
                out[model_name] = {
                    "ts": row.get("ts"),
                    "ok": bool(row.get("ok")),
                    "latency_ms": row.get("latency_ms"),
                    "ttft_ms": row.get("ttft_ms"),
                    "tok_s": row.get("tok_s"),
                    "completion_tokens": row.get("completion_tokens"),
                    "error": row.get("error"),
                }
            return out

        return self._read(op)

    @_guarded(dict)
    def history_table_rows(self, start_ms=None, end_ms=None) -> dict[str, int]:
        """Row counts for the host's cross-owner history summary only.

        Args:
            start_ms (int | None): Inclusive lower bound in UTC Unix milliseconds;
                None leaves that side unbounded.
            end_ms (int | None): Exclusive upper bound in UTC Unix milliseconds;
                None leaves that side unbounded.

        Returns:
            dict[str, int]: Table name -> row count for each table in
            `HISTORY_TABLES`. Both bounds None keeps the original full-table path
            byte-for-byte; otherwise only tables with an integer time column are
            filtered, in that column's own unit (seconds). The `_guarded` default
            `{}` when the store is unavailable.
        """

        def op(repository):
            if start_ms is None and end_ms is None:
                return {
                    table: repository.table_count(table)[0] for table in HISTORY_TABLES
                }
            start = _ceil_seconds(start_ms)
            end = _ceil_seconds(end_ms)
            if start is not None and end is not None and start >= end:
                return {table: 0 for table in HISTORY_TABLES}
            counts = {}
            for table in HISTORY_TABLES:
                column = HISTORY_TIME_COLUMNS.get(table)
                if column is None:
                    counts[table] = repository.table_count(table)[0]
                else:
                    counts[table] = repository.table_count_between(
                        table, column, start, end
                    )[0]
            return counts

        return self._read(op)
