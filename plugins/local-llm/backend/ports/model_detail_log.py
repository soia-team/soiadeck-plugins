from __future__ import annotations

from typing import Protocol


class ModelDetailLogPort(Protocol):
    def find_log(self, model_row: dict) -> tuple[str | None, str | None]: ...

    def tail(self, path: str, lines: int) -> str:
        """Return the last lines of one log."""
        ...

    def recent_requests(self, path: str) -> list[str]: ...
