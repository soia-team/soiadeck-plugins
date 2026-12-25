from __future__ import annotations

import re
from dataclasses import dataclass

REPO_ID = re.compile(r"[A-Za-z0-9_.\-+]+/[A-Za-z0-9_.\-+]+")


@dataclass(frozen=True, slots=True)
class MarketDetailRequest:
    rid: str
    source: str
    valid: bool

    @classmethod
    def parse(cls, rid, source):
        rid = (rid or "").strip()
        if source not in ("hf", "ms"):
            source = "hf"
        return cls(rid=rid, source=source, valid=bool(REPO_ID.fullmatch(rid)))

    @property
    def cache_key(self):
        return ("model", self.rid, self.source)
