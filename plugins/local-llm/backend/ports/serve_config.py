from __future__ import annotations

from typing import Protocol


class ServeConfigPort(Protocol):
    def specs(self) -> dict: ...

    def port_for(self, config: str) -> int | None: ...

    def config_for_model(self, path: str) -> str | None: ...
