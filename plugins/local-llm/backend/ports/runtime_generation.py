from __future__ import annotations

from typing import Protocol


class RuntimeGenerationPort(Protocol):
    def model_generation(self, config: str, row: dict | None) -> str | None: ...

    def fleet_generation(self, rows_by_config: dict) -> str | None: ...
