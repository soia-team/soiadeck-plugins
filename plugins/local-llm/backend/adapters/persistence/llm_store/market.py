"""Market wire packing and cache projections over the plugin database."""

from __future__ import annotations

import json
import time

from ._shared import _guarded, _int, _num


class MarketMixin:
    _MARKET_COLUMNS = (
        "source",
        "repo_id",
        "author",
        "name",
        "format",
        "quant_bits",
        "size_bytes",
        "size_basis",
        "params_total",
        "params_active",
        "is_moe",
        "pipeline_tag",
        "is_gated",
        "downloads",
        "likes",
        "last_modified_at",
        "arch_json",
        "fit_label",
        "fit_pct",
        "max_ctx",
        "machine_key",
        "fetched_at",
    )
    _MARKET_INT = (
        "quant_bits",
        "size_bytes",
        "params_total",
        "params_active",
        "downloads",
        "likes",
        "max_ctx",
        "fetched_at",
    )
    _MARKET_TRI = ("is_moe", "is_gated")
    _MARKET_ALIAS = {
        "repo_id": ("repo_id", "id"),
        "pipeline_tag": ("pipeline_tag", "task"),
        "is_moe": ("is_moe", "moe"),
        "is_gated": ("gated",),
        "last_modified_at": ("last_modified",),
    }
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
    _MARKET_DETAIL_COLUMNS = (
        "source",
        "repo_id",
        "license",
        "readme",
        "files_json",
        "weight_bytes",
        "total_bytes",
        "page_url",
        "fetched_at",
    )
    _MARKET_SORTS = ("downloads", "likes", "modified", "size", "fit")
    _MARKET_SORT_DEFAULT = "downloads"

    @classmethod
    def _market_pick(cls, row, col):
        for k in cls._MARKET_ALIAS.get(col, (col,)):
            v = row.get(k)
            if v is not None:
                return v
        return None

    @classmethod
    def _market_arch_json(cls, row):
        raw = row.get("arch_json")
        if isinstance(raw, str):
            return raw or None
        arch = row.get("arch")
        if not isinstance(arch, dict) or not arch:
            return None
        d = dict(arch)
        basis = row.get("basis")
        if basis:
            d["basis"] = basis
        try:
            return json.dumps(d, ensure_ascii=False)
        except (TypeError, ValueError):
            return None

    @classmethod
    def _market_pack(cls, row, mkey, now):
        has_fit = row.get("fit_label") is not None
        out = []
        for col in cls._MARKET_COLUMNS:
            if col == "arch_json":
                v = cls._market_arch_json(row)
            elif col == "machine_key":
                v = mkey if has_fit else None
            elif col == "fetched_at":
                v = _int(cls._market_pick(row, col)) or now
            elif col in cls._MARKET_TRI:
                v = cls._market_pick(row, col)
                v = None if v is None else int(bool(v))
            elif col in cls._MARKET_INT:
                v = _int(cls._market_pick(row, col))
            elif col == "fit_pct":
                v = _num(cls._market_pick(row, col))
            else:
                v = cls._market_pick(row, col)
            out.append(v)
        return tuple(out)

    @staticmethod
    def _market_norm_tags(tags):
        out, seen = [], set()
        for t in tags or []:
            if isinstance(t, dict):
                tag, cat, zh = t.get("tag"), t.get("category"), t.get("label_zh")
            else:
                tag, cat, zh = t, None, None
            tag = str(tag or "").strip().lower()
            if not tag or tag in seen:
                continue
            seen.add(tag)
            out.append((tag, cat or None, zh or None))
        return out

    def _market_tag_ids(self, repository, tags):
        rows = self._market_norm_tags(tags)
        if not rows:
            return {}
        repository.upsert_tags(rows)
        names = [r[0] for r in rows]
        return {r["tag"]: r["tag_id"] for r in repository.tag_ids(names)}

    def _market_write_tags(self, repository, source, repo_id, tags):
        ids = self._market_tag_ids(repository, tags)
        repository.delete_model_tags((source, repo_id))
        if ids:
            repository.insert_model_tags(
                [(source, repo_id, tid) for tid in ids.values()]
            )

    def _market_attach_tags(self, repository, rows):
        if not rows:
            return
        want = {(r["source"], r["repo_id"]) for r in rows}
        srcs = sorted({r["source"] for r in rows})
        ids = sorted({r["repo_id"] for r in rows})
        cur = repository.attach_tags((srcs, ids))
        by = {}
        for row in cur:
            k = (row["source"], row["repo_id"])
            if k in want:
                by.setdefault(k, []).append(row["tag"])
        for r in rows:
            r["tags"] = by.get((r["source"], r["repo_id"]), [])

    @_guarded(0)
    def market_upsert_models(self, rows, mkey=None, now=None) -> int:
        """Insert or update market model rows (`t_llm_market_models`).

        Args:
            rows (Iterable[dict]): Market model rows, accepting legacy alias keys
                (see `_MARKET_ALIAS`, e.g. `id` for `repo_id`, `task` for
                `pipeline_tag`); rows missing `source` or repo id are dropped.
                Per-row `tags` (if present) fully replaces that model's tag set.
            mkey (str | None): Machine fingerprint stamped onto rows that carry a
                `fit_label`; defaults to `self.machine_key()`.
            now (int | None): Override `fetched_at` default for rows that omit it.

        Returns:
            int: Number of rows upserted (after dropping invalid rows); the
            `_guarded` default 0 when the store is unavailable.
        """
        rows = [
            r
            for r in (rows or [])
            if isinstance(r, dict)
            and r.get("source")
            and self._market_pick(r, "repo_id")
        ]
        if not rows:
            return 0
        now_i = _int(now) or int(time.time())
        key = mkey if mkey is not None else self.machine_key()

        def op(repository, _now):
            repository.upsert_market_models(
                [self._market_pack(r, key, now_i) for r in rows]
            )
            for r in rows:
                if "tags" in r:
                    self._market_write_tags(
                        repository,
                        r["source"],
                        self._market_pick(r, "repo_id"),
                        r["tags"],
                    )

        self._command(op)
        return len(rows)

    @_guarded(0)
    def market_update_fit(self, rows, mkey=None) -> int:
        """Update fit-judgement fields on existing market model rows.

        Args:
            rows (Iterable[dict]): `{"source", "repo_id" (or "id"), "fit_label",
                "fit_pct", "max_ctx", "arch"/"arch_json"}` updates; rows missing
                `source` or repo id are dropped.
            mkey (str | None): Machine fingerprint stamped when `fit_label` is set;
                defaults to `self.machine_key()`.

        Returns:
            int: Number of rows updated (falls back to the payload length when the
            driver does not report a row count); the `_guarded` default 0 when the
            store is unavailable.
        """
        rows = [
            r
            for r in (rows or [])
            if isinstance(r, dict)
            and r.get("source")
            and self._market_pick(r, "repo_id")
        ]
        if not rows:
            return 0
        key = mkey if mkey is not None else self.machine_key()
        payload = []
        for r in rows:
            label = r.get("fit_label")
            payload.append(
                (
                    label,
                    _num(r.get("fit_pct")),
                    _int(r.get("max_ctx")),
                    key if label is not None else None,
                    self._market_arch_json(r),
                    r.get("source"),
                    self._market_pick(r, "repo_id"),
                )
            )

        def op(repository, _now):
            cur = repository.update_market_fit(payload)
            return cur if (cur or 0) >= 0 else len(payload)

        return self._command(op)

    @_guarded(dict)
    def market_upsert_tags(self, tags) -> dict:
        """Insert or update tag definitions (`t_llm_market_tags`), by tag name.

        Args:
            tags (Iterable[str | dict]): Tag names, or `{"tag","category",
                "label_zh"}` dicts; normalized (trimmed/lower-cased) and
                deduplicated before writing.

        Returns:
            dict[str, int]: Normalized tag name -> `tag_id`; the `_guarded` default
            `{}` when the store is unavailable.
        """

        def op(repository, _now):
            return self._market_tag_ids(repository, tags)

        return self._command(op)

    @_guarded(False)
    def market_set_model_tags(self, source, repo_id, tags) -> bool:
        """Replace one model's full tag set (`t_llm_market_model_tags`).

        Args:
            source (str): Market source key.
            repo_id (str): Repo id within that source.
            tags (Iterable[str | dict]): Full replacement tag set for this model
                (existing tag relations for `(source, repo_id)` are deleted first).

        Returns:
            bool: True on success; False when `source`/`repo_id` is falsy (no-op),
            or the `_guarded` default when the store is unavailable.
        """
        if not source or not repo_id:
            return False

        def op(repository, _now):
            self._market_write_tags(repository, source, repo_id, tags)

        self._command(op)
        return True

    @_guarded(False)
    def market_upsert_detail(self, source, repo_id, detail, now=None) -> bool:
        """Insert or update one model's detail cache (`t_llm_market_details`).

        Args:
            source (str): Market source key.
            repo_id (str): Repo id within that source.
            detail (dict): `license`, `readme`, `files` (or pre-serialized
                `files_json`), `weight_bytes`, `total_bytes`, `page_url`. On
                conflict, only non-null incoming fields overwrite existing ones.
            now (int | None): Override `fetched_at`; defaults to `time.time()`.

        Returns:
            bool: True on success; False when `source`/`repo_id` is falsy (no-op),
            or the `_guarded` default when the store is unavailable.
        """
        if not source or not repo_id:
            return False
        d = dict(detail or {})
        files = d.get("files_json")
        if files is None and d.get("files") is not None:
            try:
                files = json.dumps(d["files"], ensure_ascii=False)
            except (TypeError, ValueError):
                files = None
        vals = (
            source,
            repo_id,
            d.get("license"),
            d.get("readme"),
            files,
            _int(d.get("weight_bytes")),
            _int(d.get("total_bytes")),
            d.get("page_url"),
            _int(now) or int(time.time()),
        )

        def op(repository, _now):
            repository.upsert_detail(vals)

        self._command(op)
        return True

    @_guarded(False)
    def market_upsert_vendor(self, source, slug, info, now=None) -> bool:
        """Insert or update one vendor's cache row (`t_llm_market_vendors`).

        Args:
            source (str): Market source key.
            slug (str): Vendor slug within that source.
            info (dict): `name_zh`, `avatar_url`, `github`, `org_type`, `kind`,
                `kind_basis`, `models_count`. On conflict, only non-null incoming
                fields overwrite existing ones.
            now (int | None): Override `fetched_at`; defaults to `time.time()`.

        Returns:
            bool: True on success; False when `source`/`slug` is falsy (no-op), or
            the `_guarded` default when the store is unavailable.
        """
        if not source or not slug:
            return False
        now_i = _int(now) or int(time.time())
        info = info or {}

        def op(repository, _now):
            repository.upsert_vendor(
                (
                    source,
                    slug,
                    info.get("name_zh"),
                    info.get("avatar_url"),
                    info.get("github"),
                    _int(info.get("org_type")),
                    info.get("kind"),
                    info.get("kind_basis"),
                    _int(info.get("models_count")),
                    now_i,
                )
            )

        self._command(op)
        return True

    def _market_unpack(self, row, cur_key, now, max_age):
        d = dict(row)
        d["id"] = d.get("repo_id")
        d["is_moe"] = None if d.get("is_moe") is None else bool(d["is_moe"])
        raw_gated = d.pop("is_gated", None)
        d["gated"] = None if raw_gated is None else bool(raw_gated)
        d["moe"], d["task"] = d["is_moe"], d.get("pipeline_tag")
        d["last_modified"] = d.pop("last_modified_at", None)

        raw_arch, arch = d.pop("arch_json", None), None
        if raw_arch:
            try:
                arch = json.loads(raw_arch)
            except (ValueError, TypeError):
                arch = None
        if not isinstance(arch, dict) or not arch:
            arch = None
        basis = arch.pop("basis", None) if arch else None
        d["arch"] = arch
        d["basis"] = basis if arch else "size-only"

        fetched = d.get("fetched_at") or 0
        d["age_s"] = max(0, now - fetched) if fetched else None
        d["stale"] = d["age_s"] is None or d["age_s"] > max_age
        d["fit_stale"] = cur_key is None or d.get("machine_key") != cur_key
        if d["fit_stale"]:
            d["fit_label"] = d["fit_pct"] = d["max_ctx"] = None
        return d

    @staticmethod
    def _market_like(q):
        s = str(q).strip().lower()
        return (
            "%" + s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        )

    @_guarded(list)
    def market_list_models(
        self,
        q=None,
        source=None,
        fmt=None,
        task=None,
        quant_bits=None,
        fit=None,
        tags=None,
        sort=None,
        limit=60,
        offset=0,
        max_age=1800,
        with_tags=False,
        now=None,
        mkey=None,
    ) -> list:
        """Search/list cached market models with filters, sorting and paging.

        Args:
            q (str | None): Case-insensitive substring match against repo_id/name/author.
            source (str | None): Restrict to one market source.
            fmt (str | None): Restrict to one format (matched upper-cased).
            task (str | None): Restrict to one `pipeline_tag`.
            quant_bits (int | None): Restrict to one quantization bit-width.
            fit (str | None): Restrict to one `fit_label`, scoped to the current
                machine key; returns `[]` immediately when no machine key is available.
            tags (str | Iterable[str] | None): Require the model to carry these tag(s).
            sort (str | None): One of `_MARKET_SORTS` (`downloads`, `likes`,
                `modified`, `size`, `fit`); defaults to `_MARKET_SORT_DEFAULT`.
            limit (int): Max rows returned, clamped to `[1, 500]`.
            offset (int): Rows to skip, clamped to `>= 0`.
            max_age (int): Staleness threshold (seconds) used to set each row's
                `stale` flag.
            with_tags (bool): When True, attach each model's tag list.
            now (int | None): Override "current time" for staleness calc.
            mkey (str | None): Override the machine key used for `fit`/fit-staleness
                checks; defaults to `self.machine_key()`.

        Returns:
            list[dict]: Matching model rows (unpacked wire dicts) ordered per
            `sort`; the `_guarded` default `[]` when the store is unavailable.
        """
        sort = sort or self._MARKET_SORT_DEFAULT

        def op(repository):
            now_i = _int(now) or int(time.time())
            cur_key = self.machine_key() if mkey is None else mkey
            filters, args = [], []
            if source:
                filters.append("source")
                args.append(source)
            if fmt:
                filters.append("format")
                args.append(str(fmt).upper())
            if task:
                filters.append("task")
                args.append(task)
            if quant_bits is not None:
                filters.append("quant_bits")
                args.append(_int(quant_bits))
            if fit:
                if not cur_key:
                    return []
                filters.append("fit")
                args += [fit, cur_key]
            if q:
                filters.append("query")
                args += [self._market_like(q)] * 3
            for t in (
                tags
                if isinstance(tags, (list, tuple, set))
                else ([tags] if tags else [])
            ):
                filters.append("tag")
                args.append(str(t).strip().lower())
            out = [
                self._market_unpack(r, cur_key, now_i, max_age)
                for r in repository.search_market_models(
                    filters,
                    sort,
                    args,
                    max(1, min(_int(limit) or 60, 500)),
                    max(0, _int(offset) or 0),
                )
            ]
            if with_tags:
                self._market_attach_tags(repository, out)
            return out

        return self._read(op)

    @_guarded(None)
    def market_get_model(self, source, repo_id, max_age=1800, now=None, mkey=None):
        """Read one cached market model row, with its tags attached.

        Args:
            source (str): Market source key.
            repo_id (str): Repo id within that source.
            max_age (int): Staleness threshold (seconds) used to set `stale`.
            now (int | None): Override "current time" for staleness calc.
            mkey (str | None): Override the machine key used for fit-staleness
                checks; defaults to `self.machine_key()`.

        Returns:
            dict | None: The unpacked model row with `tags` attached, or None when
            missing or `source`/`repo_id` is falsy; the `_guarded` default None
            when the store is unavailable.
        """
        if not source or not repo_id:
            return None

        def op(repository):
            now_i = _int(now) or int(time.time())
            row = repository.get_market_model((source, repo_id))
            if row is None:
                return None
            d = self._market_unpack(
                row, self.machine_key() if mkey is None else mkey, now_i, max_age
            )
            self._market_attach_tags(repository, [d])
            return d

        return self._read(op)

    @_guarded(None)
    def market_get_detail(self, source, repo_id, max_age=86400, now=None):
        """Read one cached model detail row.

        Args:
            source (str): Market source key.
            repo_id (str): Repo id within that source.
            max_age (int): Staleness threshold (seconds) used to set `stale`.
            now (int | None): Override "current time" for staleness calc.

        Returns:
            dict | None: `{"id","license","readme","files","weight_bytes",
            "total_bytes","page_url","fetched_at","age_s","stale", ...}`, or None
            when missing or `source`/`repo_id` is falsy; the `_guarded` default
            None when the store is unavailable.
        """
        if not source or not repo_id:
            return None

        def op(repository):
            now_i = _int(now) or int(time.time())
            row = repository.get_detail((source, repo_id))
            if row is None:
                return None
            d = dict(row)
            d["id"] = d.get("repo_id")
            raw = d.pop("files_json", None)
            try:
                d["files"] = json.loads(raw) if raw else None
            except (ValueError, TypeError):
                d["files"] = None
            fetched = d.get("fetched_at") or 0
            d["age_s"] = max(0, now_i - fetched) if fetched else None
            d["stale"] = d["age_s"] is None or d["age_s"] > max_age
            return d

        return self._read(op)

    @_guarded(
        lambda: {
            "rows": 0,
            "newest": None,
            "age_s": None,
            "stale": True,
            "available": False,
        }
    )
    def market_cache_status(self, source=None, max_age=1800, now=None) -> dict:
        """Summarize market cache freshness (row count + newest fetch age).

        Args:
            source (str | None): Restrict the count to one market source; None
                counts across all sources.
            max_age (int): Staleness threshold (seconds) used to set `stale`.
            now (int | None): Override "current time" for the age calc.

        Returns:
            dict: `{"rows","newest","age_s","stale","available"}`; the `_guarded`
            default is the same shape with `available: False` when the store is
            unavailable.
        """

        def op(repository):
            now_i = _int(now) or int(time.time())
            if source:
                row = repository.source_cache_status((source,))
            else:
                row = repository.cache_status()
            n, newest = row[0] or 0, row[1]
            age = max(0, now_i - newest) if newest else None
            return {
                "rows": n,
                "newest": newest,
                "age_s": age,
                "stale": not n or age is None or age > max_age,
                "available": True,
            }

        return self._read(op)

    @_guarded(list)
    def market_tags(self, category=None, limit=200, min_models=1) -> list:
        """List tag definitions with their attached-model counts.

        Args:
            category (str | None): Restrict to one tag category.
            limit (int): Max rows returned, clamped to `[1, 2000]`.
            min_models (int): Minimum attached-model count for a tag to be included.

        Returns:
            list[dict]: `{"tag","category","label_zh","models"}` rows ordered by
            model count descending then tag ascending; the `_guarded` default `[]`
            when the store is unavailable.
        """

        def op(repository):
            return repository.list_market_tags(
                category,
                max(0, _int(min_models) or 0),
                max(1, min(_int(limit) or 200, 2000)),
            )

        return self._read(op)

    @_guarded(None)
    def market_get_vendor(self, source, slug):
        """Read one cached vendor row.

        Args:
            source (str): Market source key.
            slug (str): Vendor slug within that source.

        Returns:
            dict | None: Vendor row (`source`, `slug`, `name_zh`, `avatar_url`,
            `github`, `org_type`, `kind`, `kind_basis`, `models_count`,
            `fetched_at`), or None when missing or `source`/`slug` is falsy; the
            `_guarded` default None when the store is unavailable.
        """
        if not source or not slug:
            return None

        def op(repository):
            row = repository.get_vendor((source, slug))
            return dict(row) if row else None

        return self._read(op)

    @_guarded(list)
    def market_vendors(self, source=None, kind=None, limit=200) -> list:
        """List cached vendor rows with optional source/kind filters.

        Args:
            source (str | None): Restrict to one market source.
            kind (str | None): Restrict to one vendor kind.
            limit (int): Max rows returned, clamped to `[1, 500]`.

        Returns:
            list[dict]: Vendor rows ordered by `models_count` descending then slug
            ascending; the `_guarded` default `[]` when the store is unavailable.
        """

        def op(repository):
            return repository.list_vendors(
                source, kind, max(1, min(int(limit or 200), 500))
            )

        return self._read(op)
