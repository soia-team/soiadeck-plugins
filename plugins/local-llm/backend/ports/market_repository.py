from __future__ import annotations

from typing import Protocol


class MarketRepositoryPort(Protocol):
    def available(self) -> bool: ...

    def list_models(
        self, *, source, fmt, task, quant_bits, fit, sort, limit, offset
    ) -> list | None: ...

    def upsert_models(self, rows) -> None: ...

    def upsert_vendor(self, source, slug, info) -> None: ...
