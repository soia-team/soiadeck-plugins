"""SQL statements of the plugin database; the caller owns the transaction."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from typing import Any

from .schema import (
    HISTORY_TABLES,
    HISTORY_TIME_COLUMNS,
    MODEL_CATALOG_DOMAIN,
    PLUGIN_ID,
)

_MODEL_COLUMNS = (
    "name", "path", "size_bytes", "size_human", "format", "quant_bits", "quant_label", "model_type",
    "layers", "shards", "files", "is_thinking_supported", "engines_supported_json", "role", "draft_path",
    "config", "port", "usage_note", "accel", "config_summary_json", "expected_engine", "scan_version",
    "dir_modified_at", "scanned_at",
)  # fmt: skip
_RUNTIME_COLUMNS = (
    "name", "state", "pid", "port", "engine", "role", "is_listening", "rss_mb", "cpu_pct",
    "is_downloading", "started_at", "updated_at",
)  # fmt: skip
_TEST_COLUMNS = (
    "tested_at", "model", "config", "port", "is_ok", "latency_ms", "tok_s", "completion_tokens", "error",
    "ttft_ms",
)  # fmt: skip
_MARKET_COLUMNS = (
    "source", "repo_id", "author", "name", "format", "quant_bits", "size_bytes", "size_basis",
    "params_total", "params_active", "is_moe", "pipeline_tag", "is_gated", "downloads", "likes",
    "last_modified_at", "arch_json", "fit_label", "fit_pct", "max_ctx", "machine_key", "fetched_at",
)  # fmt: skip
_DETAIL_COLUMNS = (
    "source", "repo_id", "license", "readme", "files_json", "weight_bytes", "total_bytes", "page_url",
    "fetched_at",
)  # fmt: skip
_VENDOR_COLUMNS = (
    "source", "slug", "name_zh", "avatar_url", "github", "org_type", "kind", "kind_basis", "models_count",
    "fetched_at",
)  # fmt: skip
# A search row often lacks what an earlier detail read filled in; keep those values.
_MARKET_STICKY = {
    "size_bytes": "size_bytes",
    "size_basis": "size_bytes",
    "params_total": "params_total",
    "params_active": "params_active",
    "arch_json": "arch_json",
    "fit_label": "fit_label",
    "fit_pct": "fit_label",
    "max_ctx": "fit_label",
    "machine_key": "fit_label",
}
_TEST_WIRE = (
    "tested_at AS ts, model, config, port, is_ok AS ok, latency_ms, ttft_ms, tok_s, completion_tokens, error"
)
_MARKET_ORDER = {
    "downloads": "downloads DESC",
    "likes": "likes DESC",
    "modified": "last_modified_at DESC",
    "size": "size_bytes IS NULL, size_bytes ASC",
    "fit": "fit_pct IS NULL, fit_pct ASC",
}
# SQLite builds may cap bound parameters at 999.
_IN_CHUNK = 400


def _marks(count: int) -> str:
    return ", ".join("?" * count)


def _insert(table: str, columns: Sequence[str]) -> str:
    return f"INSERT INTO {table}({', '.join(columns)}) VALUES ({_marks(len(columns))})"


def _upsert(table: str, columns: Sequence[str], keys: Sequence[str], assignments: dict[str, str] | None = None) -> str:
    rules = assignments or {}
    updates = ", ".join(f"{c} = {rules.get(c, f'excluded.{c}')}" for c in columns if c not in keys)
    return f"{_insert(table, columns)} ON CONFLICT({', '.join(keys)}) DO UPDATE SET {updates}"


def _chunks(values: Iterable[Any]) -> Iterable[list[Any]]:
    items = list(values)
    for start in range(0, len(items), _IN_CHUNK):
        yield items[start : start + _IN_CHUNK]


class LlmRepository:
    """Reads and writes inside one transaction; only plain values leave it."""

    def __init__(self, connection: sqlite3.Connection):
        self._db = connection

    def _all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        return [dict(row) for row in self._db.execute(sql, tuple(params))]

    def _one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        row = self._db.execute(sql, tuple(params)).fetchone()
        return dict(row) if row is not None else None

    def _tuple(self, sql: str, params: Sequence[Any] = ()) -> tuple | None:
        row = self._db.execute(sql, tuple(params)).fetchone()
        return tuple(row) if row is not None else None

    def _run(self, sql: str, params: Sequence[Any] = ()) -> int:
        return self._db.execute(sql, tuple(params)).rowcount

    def _many(self, sql: str, rows: Iterable[Sequence[Any]]) -> int:
        payload = [tuple(row) for row in rows]
        return self._db.executemany(sql, payload).rowcount if payload else 0

    def _prune_absent(self, table: str, names: Iterable[str]) -> int:
        keep = set(names)
        gone = [(row[0],) for row in self._db.execute(f"SELECT name FROM {table}") if row[0] not in keep]
        return self._many(f"DELETE FROM {table} WHERE name = ?", gone)

    def _named(self, table: str, columns: Sequence[str], names: Iterable[str]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for part in _chunks(names):
            out += self._all(f"SELECT {', '.join(columns)} FROM {table} WHERE name IN ({_marks(len(part))})", part)
        return out

    # models and runtime

    def upsert_assets(self, rows=()):
        return self._many(_upsert("t_llm_models", _MODEL_COLUMNS, ("name",)), rows)

    def upsert_runtime(self, rows=()):
        return self._many(_upsert("t_llm_runtime", _RUNTIME_COLUMNS, ("name",)), rows)

    def all_models(self):
        return self._all(f"SELECT {', '.join(_MODEL_COLUMNS)} FROM t_llm_models")

    def named_models(self, names=()):
        return self._named("t_llm_models", _MODEL_COLUMNS, names)

    def prune_models(self, names=()):
        return self._prune_absent("t_llm_models", names)

    def all_runtime(self):
        return self._all(f"SELECT {', '.join(_RUNTIME_COLUMNS)} FROM t_llm_runtime")

    def named_runtime(self, names=()):
        return self._named("t_llm_runtime", _RUNTIME_COLUMNS, names)

    def prune_runtime(self, names=()):
        return self._prune_absent("t_llm_runtime", names)

    def asset_scan_state(self, params):
        return self._one("SELECT path, dir_modified_at, scan_version FROM t_llm_models WHERE name = ?", params)

    def bump_model_catalog(self) -> None:
        changed = self._run(
            "UPDATE t_plugin_revisions SET version = version + 1 WHERE plugin_id = ? AND domain_id = ?",
            (PLUGIN_ID, MODEL_CATALOG_DOMAIN),
        )
        if changed != 1:
            raise sqlite3.IntegrityError("model catalog revision is not registered")

    def read_llm_config_json(self):
        row = self._tuple("SELECT payload_json FROM t_llm_plugin_config WHERE id = 1")
        return row[0] if row is not None else None

    def write_llm_config_json(self, payload_json):
        return self._run(_upsert("t_llm_plugin_config", ("id", "payload_json"), ("id",)), (1, payload_json))

    # samples, sessions and tests

    def insert_samples(self, rows=()):
        return self._many(_insert("t_llm_samples", ("sampled_at", "model", "pid", "rss_mb", "cpu_pct")), rows)

    def insert_test(self, params):
        return self._run(_insert("t_llm_tests", _TEST_COLUMNS), params)

    def open_sessions(self):
        return self._all("SELECT id, model, pid, started_at, peak_rss_mb FROM t_llm_sessions WHERE ended_at IS NULL")

    def insert_session(self, params):
        columns = ("model", "config", "port", "engine", "pid", "started_at", "peak_rss_mb")
        return self._run(_insert("t_llm_sessions", columns), params)

    def update_peak(self, params):
        return self._run("UPDATE t_llm_sessions SET peak_rss_mb = ? WHERE id = ?", params)

    def session_sample_peak(self, params):
        return self._tuple(
            "SELECT max(sampled_at), max(rss_mb) FROM t_llm_samples WHERE model = ? AND pid = ? AND sampled_at >= ?",
            params,
        )

    def end_session(self, params):
        return self._run("UPDATE t_llm_sessions SET ended_at = ?, peak_rss_mb = ? WHERE id = ?", params)

    # history

    def model_usage(self, params):
        now = params[0]
        return self._all(
            "SELECT model, count(*) AS runs, sum(coalesce(ended_at, ?) - started_at) AS seconds, "
            "max(coalesce(ended_at, ?)) AS last_at FROM t_llm_sessions GROUP BY model ORDER BY seconds DESC",
            (now, now),
        )

    def daily_sessions(self, params):
        return self._all(
            "SELECT started_at, coalesce(ended_at, ?) AS ended_at FROM t_llm_sessions "
            "WHERE model = ? AND coalesce(ended_at, ?) >= ?",
            params,
        )

    def daily_tests(self, params):
        return self._all(
            "SELECT tested_at AS ts, is_ok AS ok, coalesce(ttft_ms, latency_ms) AS ms FROM t_llm_tests "
            "WHERE model = ? AND tested_at >= ?",
            params,
        )

    def event_sessions(self, params):
        return self._all(
            "SELECT started_at, ended_at FROM t_llm_sessions WHERE model = ? ORDER BY started_at DESC LIMIT 40", params
        )

    def event_tests(self, params):
        return self._all(
            "SELECT tested_at AS ts, is_ok AS ok, error, coalesce(ttft_ms, latency_ms) AS ms FROM t_llm_tests "
            "WHERE model = ? ORDER BY tested_at DESC LIMIT 40",
            params,
        )

    def sample_buckets(self, params):
        return self._all(
            "SELECT CAST(sampled_at / ? AS INTEGER) * ? AS ts, avg(rss_mb) AS rss_avg, max(rss_mb) AS rss_peak, "
            "avg(cpu_pct) AS cpu_avg, max(cpu_pct) AS cpu_peak, count(*) AS n FROM t_llm_samples "
            "WHERE model = ? AND sampled_at >= ? GROUP BY ts ORDER BY ts",
            params,
        )

    def history_sessions(self, params):
        return self._all(
            "SELECT id, config, port, engine, pid, started_at, ended_at, peak_rss_mb FROM t_llm_sessions "
            "WHERE model = ? ORDER BY started_at DESC LIMIT ?",
            params,
        )

    def window_runtime(self, params):
        return self._tuple(
            "SELECT sum(min(coalesce(ended_at, ?), ?) - max(started_at, ?)) FROM t_llm_sessions "
            "WHERE model = ? AND coalesce(ended_at, ?) > ? AND started_at < ?",
            params,
        )

    def history_tests(self, params):
        return self._all(
            "SELECT tested_at AS ts, config, port, is_ok AS ok, latency_ms, tok_s, completion_tokens, error, ttft_ms "
            "FROM t_llm_tests WHERE model = ? ORDER BY tested_at DESC LIMIT ?",
            params,
        )

    def test_stats(self, params):
        return self._tuple(
            "SELECT count(*), sum(is_ok), avg(CASE WHEN is_ok = 1 THEN latency_ms END), "
            "avg(CASE WHEN is_ok = 1 THEN tok_s END), avg(CASE WHEN is_ok = 1 THEN ttft_ms END) "
            "FROM t_llm_tests WHERE model = ? AND tested_at >= ?",
            params,
        )

    def token_series(self, names):
        out = []
        for part in _chunks(names):
            out += self._all(
                f"SELECT model, tested_at AS ts, tok_s FROM t_llm_tests WHERE model IN ({_marks(len(part))}) "
                "AND is_ok = 1 AND tok_s IS NOT NULL ORDER BY model, tested_at DESC",
                part,
            )
        return out

    def running_sessions(self):
        return self._all(
            "SELECT id, model, config, port, engine, pid, started_at, peak_rss_mb FROM t_llm_sessions "
            "WHERE ended_at IS NULL ORDER BY started_at"
        )

    def last_test(self):
        return self._one(f"SELECT {_TEST_WIRE} FROM t_llm_tests ORDER BY tested_at DESC LIMIT 1")

    def latest_tests_by_models(self, names=()):
        out = []
        for part in _chunks(n for n in names if n):
            out += self._all(
                f"SELECT {_TEST_WIRE} FROM t_llm_tests WHERE model IN ({_marks(len(part))}) "
                "ORDER BY model, tested_at DESC",
                part,
            )
        return out

    def table_count(self, table):
        if table not in HISTORY_TABLES:
            raise ValueError("unknown history table")
        return self._tuple(f"SELECT count(*) FROM {table}")

    def table_count_between(self, table, column, start, end):
        """Count one history table inside a half-open time range."""
        if HISTORY_TIME_COLUMNS.get(table) != column:
            raise ValueError("unknown history column")
        bounds = [(f"{column} >= ?", start), (f"{column} < ?", end)]
        used = [(clause, value) for clause, value in bounds if value is not None]
        where = f" WHERE {' AND '.join(clause for clause, _ in used)}" if used else ""
        return self._tuple(f"SELECT count(*) FROM {table}{where}", [value for _, value in used])

    # market cache

    def upsert_tags(self, rows=()):
        keep = {c: f"coalesce(excluded.{c}, t_llm_market_tags.{c})" for c in ("category", "label_zh")}
        return self._many(_upsert("t_llm_market_tags", ("tag", "category", "label_zh"), ("tag",), keep), rows)

    def tag_ids(self, names=()):
        out = []
        for part in _chunks(names):
            out += self._all(f"SELECT tag, tag_id FROM t_llm_market_tags WHERE tag IN ({_marks(len(part))})", part)
        return out

    def delete_model_tags(self, params):
        return self._run("DELETE FROM t_llm_market_model_tags WHERE source = ? AND repo_id = ?", params)

    def insert_model_tags(self, rows=()):
        return self._many(
            _insert("t_llm_market_model_tags", ("source", "repo_id", "tag_id")) + " ON CONFLICT DO NOTHING", rows
        )

    def attach_tags(self, params):
        sources = list(params[0])
        out = []
        for part in _chunks(params[1]):
            out += self._all(
                "SELECT mt.source, mt.repo_id, t.tag FROM t_llm_market_model_tags mt "
                "JOIN t_llm_market_tags t ON t.tag_id = mt.tag_id "
                f"WHERE mt.source IN ({_marks(len(sources))}) AND mt.repo_id IN ({_marks(len(part))}) ORDER BY t.tag",
                [*sources, *part],
            )
        return out

    def upsert_market_models(self, rows=()):
        rules = {
            column: f"CASE WHEN excluded.{guard} IS NULL THEN t_llm_market_models.{column} ELSE excluded.{column} END"
            for column, guard in _MARKET_STICKY.items()
        }
        return self._many(_upsert("t_llm_market_models", _MARKET_COLUMNS, ("source", "repo_id"), rules), rows)

    def update_market_fit(self, rows=()):
        return self._many(
            "UPDATE t_llm_market_models SET fit_label = ?, fit_pct = ?, max_ctx = ?, machine_key = ?, "
            "arch_json = coalesce(?, arch_json) WHERE source = ? AND repo_id = ?",
            rows,
        )

    def upsert_detail(self, params):
        return self._upsert_sparse("t_llm_market_details", _DETAIL_COLUMNS, ("source", "repo_id"), params)

    def upsert_vendor(self, params):
        return self._upsert_sparse("t_llm_market_vendors", _VENDOR_COLUMNS, ("source", "slug"), params)

    def _upsert_sparse(self, table, columns, keys, params):
        """Overwrite only what the new row knows, except the fetch time."""
        rules = {c: f"coalesce(excluded.{c}, {table}.{c})" for c in columns if c != "fetched_at" and c not in keys}
        return self._run(_upsert(table, columns, keys, rules), params)

    def get_market_model(self, params):
        return self._one("SELECT * FROM t_llm_market_models WHERE source = ? AND repo_id = ?", params)

    def get_detail(self, params):
        return self._one("SELECT * FROM t_llm_market_details WHERE source = ? AND repo_id = ?", params)

    def source_cache_status(self, params):
        return self._tuple("SELECT count(*), max(fetched_at) FROM t_llm_market_models WHERE source = ?", params)

    def cache_status(self):
        return self._tuple("SELECT count(*), max(fetched_at) FROM t_llm_market_models")

    def get_vendor(self, params):
        return self._one("SELECT * FROM t_llm_market_vendors WHERE source = ? AND slug = ?", params)

    def search_market_models(self, filters, sort, args, limit, offset):
        """Apply the allowed filters; *args* holds their values in the same order."""
        clauses = {
            "source": ("source = ?", 1),
            "format": ("upper(format) = ?", 1),
            "task": ("pipeline_tag = ?", 1),
            "quant_bits": ("quant_bits = ?", 1),
            "fit": ("fit_label = ? AND machine_key = ?", 2),
            "query": (
                "(lower(repo_id) LIKE ? ESCAPE '\\' OR lower(name) LIKE ? ESCAPE '\\' "
                "OR lower(author) LIKE ? ESCAPE '\\')",
                3,
            ),
            "tag": (
                "EXISTS (SELECT 1 FROM t_llm_market_model_tags mt JOIN t_llm_market_tags t ON t.tag_id = mt.tag_id "
                "WHERE mt.source = m.source AND mt.repo_id = m.repo_id AND t.tag = ?)",
                1,
            ),
        }
        if any(name not in clauses for name in filters):
            raise ValueError("unsupported market filter")
        if sum(clauses[name][1] for name in filters) != len(args):
            raise ValueError("market filter values do not match")
        where = f" WHERE {' AND '.join(clauses[name][0] for name in filters)}" if filters else ""
        order = _MARKET_ORDER.get(sort, _MARKET_ORDER["downloads"])
        return self._all(
            f"SELECT * FROM t_llm_market_models m{where} ORDER BY {order} LIMIT ? OFFSET ?", [*args, limit, offset]
        )

    def list_market_tags(self, category, min_models, limit):
        where, params = (" WHERE t.category = ?", [category]) if category else ("", [])
        return self._all(
            "SELECT t.tag, t.category, t.label_zh, count(mt.tag_id) AS models FROM t_llm_market_tags t "
            f"LEFT JOIN t_llm_market_model_tags mt ON mt.tag_id = t.tag_id{where} GROUP BY t.tag_id "
            "HAVING models >= ? ORDER BY models DESC, t.tag LIMIT ?",
            [*params, min_models, limit],
        )

    def list_vendors(self, source, kind, limit):
        used = [(f"{column} = ?", value) for column, value in (("source", source), ("kind", kind)) if value]
        where = f" WHERE {' AND '.join(clause for clause, _ in used)}" if used else ""
        return self._all(
            f"SELECT * FROM t_llm_market_vendors{where} ORDER BY coalesce(models_count, 0) DESC, slug LIMIT ?",
            [*(value for _, value in used), limit],
        )

    # retention

    def prune_samples(self, params):
        return self._run("DELETE FROM t_llm_samples WHERE sampled_at < ?", params)

    def prune_tests(self, params):
        return self._run("DELETE FROM t_llm_tests WHERE tested_at < ?", params)

    def prune_sessions(self, params):
        return self._run("DELETE FROM t_llm_sessions WHERE ended_at IS NOT NULL AND started_at < ?", params)

    def prune_details(self, params):
        return self._run("DELETE FROM t_llm_market_details WHERE fetched_at < ?", params)

    def prune_market_models(self, params):
        return self._run("DELETE FROM t_llm_market_models WHERE fetched_at < ?", params)

    def prune_model_tags(self, params):
        return self._run(
            "DELETE FROM t_llm_market_model_tags WHERE NOT EXISTS (SELECT 1 FROM t_llm_market_models m "
            "WHERE m.source = t_llm_market_model_tags.source AND m.repo_id = t_llm_market_model_tags.repo_id "
            "AND (m.fetched_at IS NULL OR m.fetched_at >= ?))",
            params,
        )
