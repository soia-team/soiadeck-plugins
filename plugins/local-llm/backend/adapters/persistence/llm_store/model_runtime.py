"""Asset, runtime, sample, session and test commands over the plugin database."""

from __future__ import annotations

import json
import threading
import time

from ....domain.trust_remote_code import is_valid_code_digest

from ....redaction import redact_line
from ._shared import _guarded, _int, _num

_RUNTIME_STATE_LOCK = threading.Lock()


def _bump_model_catalog(repository) -> None:
    """Advance the model-catalog domain inside the caller's write transaction."""
    repository.bump_model_catalog()


def _scrub_error(text, limit=200):
    return redact_line(text, limit=limit)


class ModelRuntimeMixin:
    _ASSET_COLUMNS = (
        "name",
        "path",
        "size_bytes",
        "size_human",
        "format",
        "quant_bits",
        "quant_label",
        "model_type",
        "layers",
        "shards",
        "files",
        "is_thinking_supported",
        "engines_supported_json",
        "role",
        "draft_path",
        "config",
        "port",
        "usage_note",
        "accel",
        "config_summary_json",
        "expected_engine",
        "scan_version",
        "dir_modified_at",
        "scanned_at",
    )
    _ASSET_JSON = ("engines_supported_json", "config_summary_json")
    _ASSET_INT = (
        "size_bytes",
        "quant_bits",
        "layers",
        "shards",
        "files",
        "port",
        "scan_version",
        "scanned_at",
    )
    _ASSET_WIRE_TO_COLUMN = {
        "supports_thinking": "is_thinking_supported",
        "engines_supported": "engines_supported_json",
        "config_summary": "config_summary_json",
        "dir_mtime": "dir_modified_at",
    }

    def _pack_asset(self, row):
        out = []
        for col in self._ASSET_COLUMNS:
            wire_key = next(
                (w for w, c in self._ASSET_WIRE_TO_COLUMN.items() if c == col), col
            )
            v = row.get(wire_key)
            if col in self._ASSET_JSON:
                v = None if v is None else json.dumps(v, ensure_ascii=False)
            elif col == "is_thinking_supported":
                v = None if v is None else int(bool(v))
            elif col in self._ASSET_INT:
                v = _int(v)
            elif col == "dir_modified_at":
                v = _num(v)
            out.append(v)
        return tuple(out)

    def _unpack_asset(self, row):
        d = dict(row)
        d["supports_thinking"] = bool(d.pop("is_thinking_supported", False))
        raw_engines = d.pop("engines_supported_json", None)
        try:
            d["engines_supported"] = json.loads(raw_engines) if raw_engines else None
        except (ValueError, TypeError):
            d["engines_supported"] = None
        raw_summary = d.pop("config_summary_json", None)
        try:
            d["config_summary"] = json.loads(raw_summary) if raw_summary else None
        except (ValueError, TypeError):
            d["config_summary"] = None
        d["dir_mtime"] = d.pop("dir_modified_at", None)
        return d

    @_guarded(False)
    def upsert_assets(self, rows) -> bool:
        """Insert or update static asset rows (`t_llm_models`).

        Args:
            rows (Iterable[dict]): Wire-format asset dicts keyed like
                `model_runtime_service.py::_asset_facts()` output (`name`, `path`,
                `size_bytes`, `supports_thinking`, `engines_supported`, ...). Falsy
                input is a no-op.

        Returns:
            bool: True on success (including the no-op empty-`rows` case); the
            `_guarded` default False when the store is unavailable.
        """
        if not rows:
            return True

        def op(repository, _now):
            repository.upsert_assets([self._pack_asset(r) for r in rows])
            _bump_model_catalog(repository)

        self._command(op)
        return True

    @_guarded(dict)
    def get_assets(self, names=None) -> dict:
        """Read static asset rows, wire-key restored.

        Args:
            names (Iterable[str] | None): Asset names to fetch. None fetches every
                row; an empty iterable returns `{}` without querying.

        Returns:
            dict[str, dict]: Asset name -> unpacked wire dict (see `_unpack_asset`);
            the `_guarded` default `{}` when the store is unavailable.
        """

        def op(repository):
            if names is None:
                cur = repository.all_models()
            else:
                names_list = list(names)
                if not names_list:
                    return {}
                cur = repository.named_models(names_list)
            return {r["name"]: self._unpack_asset(r) for r in cur}

        return self._read(op)

    @_guarded(True)
    def assets_stale(self, name, dir_mtime, path=None, scan_version=None) -> bool:
        """Decide whether a cached asset row is stale and needs a fresh directory scan.

        Args:
            name (str): Asset name to look up.
            dir_mtime (float | None): Caller's freshly observed directory mtime.
            path (str | None): When given, also stale if it differs from the stored path.
            scan_version (int | None): When given, also stale if it differs from the
                stored scan version.

        Returns:
            bool: True when the row is missing, or path/scan_version/dir_mtime disagree
            with the caller's values (forcing a rescan); the `_guarded` default True
            when the store is unavailable, so callers always fall back to scanning.
        """

        def op(repository):
            row = repository.asset_scan_state((name,))
            if row is None:
                return True
            if path is not None and row["path"] != path:
                return True
            if scan_version is not None and row["scan_version"] != scan_version:
                return True
            old = row["dir_modified_at"]
            if old is None or dir_mtime is None:
                return True
            return abs(float(old) - float(dir_mtime)) > 1e-6

        return self._read(op)

    @_guarded(0)
    def prune_assets(self, names) -> int:
        """Delete asset rows whose name is not in the given keep-set.

        Args:
            names (Iterable[str]): Asset names to KEEP; every other row is deleted.
                A falsy/empty input is a no-op (nothing deleted).

        Returns:
            int: Number of rows deleted; the `_guarded` default 0 when the store is
            unavailable.
        """
        names = [n for n in (names or []) if n]
        if not names:
            return 0

        def op(repository, _now):
            deleted = repository.prune_models(names)
            if deleted:
                _bump_model_catalog(repository)
            return deleted

        return self._command(op)

    _RUNTIME_COLUMNS = (
        "name",
        "state",
        "pid",
        "port",
        "engine",
        "role",
        "is_listening",
        "rss_mb",
        "cpu_pct",
        "is_downloading",
        "started_at",
        "updated_at",
    )

    @staticmethod
    def _pack_runtime(r):
        return (
            r.get("name"),
            r.get("state"),
            _int(r.get("pid")),
            _int(r.get("port")),
            r.get("engine"),
            r.get("role"),
            None if r.get("listening") is None else int(bool(r.get("listening"))),
            _num(r.get("rss_mb")),
            _num(r.get("cpu_pct")),
            int(bool(r.get("downloading"))),
            _int(r.get("started_at")),
            _int(r.get("updated_at")) or int(time.time()),
        )

    @_guarded(False)
    def upsert_model_runtime(self, rows) -> bool:
        """Insert or update runtime snapshot rows (`t_llm_runtime`).

        Args:
            rows (Iterable[dict]): Runtime rows keyed per `_RUNTIME_COLUMNS`
                (`name`, `state`, `pid`, `port`, `engine`, `role`, `listening`,
                `rss_mb`, `cpu_pct`, `downloading`, `started_at`, `updated_at`).
                Falsy input is a no-op.

        Returns:
            bool: True on success (including the no-op empty-`rows` case); the
            `_guarded` default False when the store is unavailable.
        """
        if not rows:
            return True

        def op(repository, _now):
            repository.upsert_runtime([self._pack_runtime(r) for r in rows])
            _bump_model_catalog(repository)

        self._command(op)
        return True

    def upsert_runtime_if_changed(self, rows) -> bool:
        """Write runtime rows from a probe and prune names no longer present."""
        with _RUNTIME_STATE_LOCK:
            rows = list(rows)
            now = time.monotonic()
            if rows:
                if self.upsert_model_runtime(rows):
                    self._runtime_signature_at = now
            names = tuple(sorted(row["name"] for row in rows))
            if rows and names != getattr(self, "_runtime_names", ()):
                if self.prune_model_runtime(list(names)):
                    self._runtime_names = names
            elif not rows:
                self._runtime_names = ()
        return True

    @_guarded(dict)
    def get_model_runtime(self, names=None) -> dict:
        """Read runtime snapshot rows, wire-key restored.

        Args:
            names (Iterable[str] | None): Asset names to fetch. None fetches every
                row; an empty iterable returns `{}` without querying.

        Returns:
            dict[str, dict]: Asset name -> runtime row dict with `listening`/
            `downloading` restored to their wire booleans; the `_guarded` default
            `{}` when the store is unavailable.
        """

        def op(repository):
            if names is None:
                cur = repository.all_runtime()
            else:
                names_list = list(names)
                if not names_list:
                    return {}
                cur = repository.named_runtime(names_list)
            out = {}
            for r in cur:
                d = dict(r)
                raw_listening = d.pop("is_listening", None)
                d["listening"] = None if raw_listening is None else bool(raw_listening)
                d["downloading"] = bool(d.pop("is_downloading", False))
                out[d["name"]] = d
            return out

        return self._read(op)

    @_guarded(False)
    def prune_model_runtime(self, names) -> bool:
        """Delete runtime rows whose name is not in the given keep-set.

        Args:
            names (Iterable[str]): Asset names to KEEP; every other row is deleted.
                A falsy/empty input is a no-op (nothing deleted).

        Returns:
            bool: True on success (including the no-op case); the `_guarded`
            default False when the store is unavailable.
        """
        names = [n for n in (names or []) if n]
        if not names:
            return True

        def op(repository, _now):
            deleted = repository.prune_runtime(names)
            if deleted:
                _bump_model_catalog(repository)
            return True

        self._command(op)
        return True

    @_guarded(False)
    def record_model_samples(self, ts, rows) -> bool:
        if not rows:
            return True

        def op(repository, _now):
            repository.insert_samples(
                [
                    (
                        int(ts),
                        r.get("model"),
                        _int(r.get("pid")),
                        _num(r.get("rss_mb")),
                        _num(r.get("cpu_pct")),
                    )
                    for r in rows
                ]
            )

        self._command(op)
        return True

    @_guarded(False)
    def sync_model_sessions(self, ts, live) -> bool:
        ts = int(ts)
        if not live:
            open_rows = self._read(lambda repository: repository.open_sessions())
            if not open_rows:
                return True

        def op(repository, _now):
            open_rows = repository.open_sessions()
            open_by_key = {(r["model"], r["pid"]): r for r in open_rows}
            live_keys = set()
            for p in live:
                pid = _int(p.get("pid"))
                model = p.get("model")
                if pid is None or not model:
                    continue
                key = (model, pid)
                live_keys.add(key)
                rss = _num(p.get("rss_mb"))
                row = open_by_key.get(key)
                if row is None:
                    repository.insert_session(
                        (
                            model,
                            p.get("config"),
                            _int(p.get("port")),
                            p.get("engine"),
                            pid,
                            _int(p.get("started_at")) or ts,
                            rss,
                        )
                    )
                elif rss is not None and (
                    row["peak_rss_mb"] is None or rss > row["peak_rss_mb"]
                ):
                    repository.update_peak((rss, row["id"]))
            for key, row in open_by_key.items():
                if key in live_keys:
                    continue
                agg = repository.session_sample_peak(
                    (row["model"], row["pid"], row["started_at"])
                )
                last_ts, sample_peak = (agg[0], agg[1]) if agg else (None, None)
                peak = max(
                    [v for v in (row["peak_rss_mb"], sample_peak) if v is not None],
                    default=None,
                )
                repository.end_session(
                    (max(int(last_ts or ts), int(row["started_at"])), peak, row["id"])
                )

        self._command(op)
        return True

    @_guarded(False)
    def record_model_test(self, ts, config, result, model=None) -> bool:
        """Append one test-run outcome to `t_llm_tests`.

        Args:
            ts (int | float): Test timestamp (`tested_at`).
            config (str): Config identifier under test (`config` column).
            result (dict): Test outcome (`model`, `ok`, `port`, `latency_ms`,
                `tok_s`, `completion_tokens`, `error`, `ttft_ms`).
            model (str | None): Explicit model name; falls back to `result["model"]`
                then the literal `"unresolved"` when both are missing.

        Returns:
            bool: True on success; the `_guarded` default False when the store is
            unavailable. `result["error"]` is credential-scrubbed and truncated to
            200 chars before storage.
        """

        def op(repository, _now):
            repository.insert_test(
                (
                    int(ts),
                    model or result.get("model") or "unresolved",
                    config,
                    _int(result.get("port")),
                    1 if result.get("ok") else 0,
                    _int(result.get("latency_ms")),
                    _num(result.get("tok_s")),
                    _int(result.get("completion_tokens")),
                    _scrub_error(result.get("error"), 200),
                    _int(result.get("ttft_ms")),
                )
            )

        self._command(op)
        return True

    @staticmethod
    def _extract_trust_remote_code_map(doc: object) -> dict[str, dict]:
        if not isinstance(doc, dict):
            return {}
        raw_map = doc.get("trust_remote_code_models")
        if not isinstance(raw_map, dict):
            return {}
        out: dict[str, dict] = {}
        for key, entry in raw_map.items():
            if not isinstance(key, str) or not key:
                continue
            if not isinstance(entry, dict) or entry.get("enabled") is not True:
                continue
            out[key] = {
                "name": str(entry.get("name") or ""),
                "enabled": True,
                "updated_at": _int(entry.get("updated_at")),
                "code_digest": str(entry.get("code_digest") or ""),
            }
        return out

    @_guarded(dict)
    def get_trust_remote_code_map(self) -> dict[str, dict]:
        """Read per-model trust_remote_code opt-in map; fail closed to empty on error."""

        def op(repository):
            raw = repository.read_llm_config_json()
            if not raw:
                return {}
            try:
                doc = json.loads(raw)
            except (ValueError, TypeError):
                return {}
            return self._extract_trust_remote_code_map(doc)

        return self._read(op)

    def set_trust_remote_code(
        self,
        canonical_path: str,
        *,
        name: str,
        enabled: bool,
        code_digest: str | None = None,
    ) -> dict[str, dict]:
        """Persist one model's explicit opt-in or revocation in t_llm_plugin_config."""
        if enabled and not is_valid_code_digest(code_digest):
            raise ValueError("invalid_code_digest")

        def op(repository, now):
            raw = repository.read_llm_config_json()
            doc = {}
            if raw:
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        doc = dict(parsed)
                except (ValueError, TypeError):
                    doc = {}
            models_map = self._extract_trust_remote_code_map(doc)
            if enabled:
                models_map[canonical_path] = {
                    "name": name,
                    "enabled": True,
                    "updated_at": int(now),
                    "code_digest": str(code_digest),
                }
            else:
                models_map.pop(canonical_path, None)
            if models_map:
                doc["trust_remote_code_models"] = models_map
            else:
                doc.pop("trust_remote_code_models", None)
            repository.write_llm_config_json(
                json.dumps(doc, ensure_ascii=False, sort_keys=True)
            )
            _bump_model_catalog(repository)
            return models_map

        return self._command(op)

    def snapshot_trust_remote_code(self, canonical_path: str) -> dict | None:
        """Read exact persisted trust_remote_code entry before mutation (fail closed)."""

        def op(repository):
            raw = repository.read_llm_config_json()
            if not raw:
                return None
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise ValueError("corrupt_llm_plugin_config")
            models_map = self._extract_trust_remote_code_map(parsed)
            entry = models_map.get(canonical_path)
            return dict(entry) if isinstance(entry, dict) else None

        return self._read(op)

    def restore_trust_remote_code(
        self, canonical_path: str, entry: dict | None
    ) -> dict[str, dict]:
        """Restore exact persisted trust_remote_code entry during apply rollback."""

        def op(repository, now):
            del now
            raw = repository.read_llm_config_json()
            doc: dict = {}
            if raw:
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise ValueError("corrupt_llm_plugin_config")
                doc = dict(parsed)
            models_map = self._extract_trust_remote_code_map(doc)
            if (
                isinstance(entry, dict)
                and entry.get("enabled") is True
                and is_valid_code_digest(entry.get("code_digest"))
            ):
                models_map[canonical_path] = {
                    "name": str(entry.get("name") or ""),
                    "enabled": True,
                    "updated_at": _int(entry.get("updated_at")),
                    "code_digest": str(entry.get("code_digest")),
                }
            else:
                models_map.pop(canonical_path, None)
            if models_map:
                doc["trust_remote_code_models"] = models_map
            else:
                doc.pop("trust_remote_code_models", None)
            repository.write_llm_config_json(
                json.dumps(doc, ensure_ascii=False, sort_keys=True)
            )
            _bump_model_catalog(repository)
            return models_map

        return self._command(op)
