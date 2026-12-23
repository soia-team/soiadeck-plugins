from __future__ import annotations

import re
from dataclasses import dataclass

_TASK_SLUG = re.compile(r"[a-z0-9][a-z0-9\-]{0,59}")

_HF_SORT_KEYS = ("downloads", "likes", "modified", "trending")


@dataclass(frozen=True, slots=True)
class MarketSearchRequest:
    q: str
    source: str
    fmt: str
    sort: str
    limit: int
    task: str
    quant: int
    fit: str
    page: int

    @classmethod
    def parse(
        cls,
        q,
        source,
        fmt,
        sort,
        limit,
        task="",
        quant="",
        fit="",
        page=1,
        *,
        fit_labels=(),
    ):
        q = (q or "").strip()[:120]
        if source not in ("all", "hf", "ms"):
            source = "all"
        if fmt not in ("mlx", "gguf", "all"):
            fmt = "all"
        if sort not in _HF_SORT_KEYS:
            sort = "downloads"
        task = (task or "").strip().lower()
        if not _TASK_SLUG.fullmatch(task):
            task = ""
        try:
            quant = int(quant) if str(quant or "").strip() else 0
        except (TypeError, ValueError):
            quant = 0
        if not 1 <= quant <= 32:
            quant = 0
        if fit not in set(fit_labels):
            fit = ""
        try:
            limit = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            limit = 30
        try:
            page = max(1, min(int(page), 200))
        except (TypeError, ValueError):
            page = 1
        return cls(
            q=q,
            source=source,
            fmt=fmt,
            sort=sort,
            limit=limit,
            task=task,
            quant=quant,
            fit=fit,
            page=page,
        )

    @property
    def cache_key(self):
        return (
            "search",
            self.q,
            self.source,
            self.fmt,
            self.sort,
            self.limit,
            self.task,
            self.quant,
            self.fit,
            self.page,
        )
