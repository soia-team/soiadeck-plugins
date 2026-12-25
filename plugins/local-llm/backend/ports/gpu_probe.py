from __future__ import annotations

from typing import Protocol


class GpuProbePort(Protocol):
    def gpu_pct(self) -> int | None: ...
