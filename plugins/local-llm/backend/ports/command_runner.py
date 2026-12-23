from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class CommandRunnerPort(Protocol):
    def run(self, cmd: Sequence[str], timeout: int = 15) -> str: ...

    def run_rc(self, cmd: Sequence[str], timeout: int = 15) -> tuple[int, str]: ...
