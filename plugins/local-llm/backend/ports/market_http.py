from __future__ import annotations

from typing import Protocol


class MarketHttpPort(Protocol):
    timeout: int
    """`MARKET_TIMEOUT`：单家上游超时秒数。"""

    def http_json(
        self, url, *, method: str = "GET", payload=None, timeout=None
    ) -> dict: ...

    def market_err_text(self, e: BaseException) -> str: ...
