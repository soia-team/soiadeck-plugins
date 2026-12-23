from __future__ import annotations

from dataclasses import dataclass

from ..dto.market_detail_request import REPO_ID


@dataclass(frozen=True, slots=True)
class MarketInstallRequest:
    rid: str
    source: str
    base: str
    operation_id: str | None = None

    @classmethod
    def parse(cls, rid, source, base, *, operation_id=None):
        return cls(
            rid=(rid or "").strip(), source=source, base=base, operation_id=operation_id
        )

    def reject_reason(self):
        if not REPO_ID.fullmatch(self.rid):
            return "provider.market.invalid_repository_id"
        if self.source not in ("hf", "ms"):
            return "provider.market.invalid_source"
        return None
