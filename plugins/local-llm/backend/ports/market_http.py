from __future__ import annotations

from typing import Protocol

from ..messages import Message


class MarketHttpPort(Protocol):
    timeout: int
    """Seconds to wait for one source."""

    def http_json(
        self, url, *, method: str = "GET", payload=None, timeout=None
    ) -> dict: ...

    def describe_failure(self, error: BaseException) -> Message: ...
