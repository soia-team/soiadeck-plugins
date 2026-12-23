from __future__ import annotations

from typing import Protocol


class ProcessScanPort(Protocol):
    def checked_process_state(self, target) -> tuple: ...

    def aria2_state(self, path) -> tuple: ...
