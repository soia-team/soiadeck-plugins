from __future__ import annotations

from ...adapters.persistence import llm_store


class SqliteMarketRepositoryAdapter:
    def __init__(self):
        self._store = llm_store.default_store()

    def available(self):
        return self._store.available()

    def machine_key(self):
        return self._store.machine_key()

    def list_models(self, *, source, fmt, task, quant_bits, fit, sort, limit, offset):
        try:
            return self._store.market_list_models(
                source=source,
                fmt=fmt,
                task=task,
                quant_bits=quant_bits,
                fit=fit,
                sort=sort,
                limit=limit,
                offset=offset,
                mkey=self._store.machine_key(),
            )
        except Exception:  # noqa: BLE001
            return None

    def upsert_models(self, rows):
        self._store.market_upsert_models(rows, mkey=self._store.machine_key())

    def upsert_vendor(self, source, slug, info):
        self._store.market_upsert_vendor(source, slug, info)
