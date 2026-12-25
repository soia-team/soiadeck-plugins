from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class MarketSearchResponse:
    query: str
    page: int
    limit: int
    sources: list
    has_more: bool
    filtered_out: int
    models: list
    from_cache: bool = False
    cache_age_s: int | None = field(default=None)

    def to_wire(self):
        out = {
            "query": self.query,
            "page": self.page,
            "limit": self.limit,
            "sources": self.sources,
            "has_more": self.has_more,
            "filtered_out": self.filtered_out,
        }
        if self.from_cache:
            out["from_cache"] = True
            out["cache_age_s"] = self.cache_age_s
        out["models"] = self.models
        return out
