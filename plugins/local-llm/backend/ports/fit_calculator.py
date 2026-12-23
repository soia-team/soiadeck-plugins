from __future__ import annotations

from typing import Protocol
from collections.abc import Sequence


class FitCalculatorPort(Protocol):
    tiers: Sequence[tuple]
    """`FIT_TIERS`：((阈值百分比 | None, 档名), …)，末项无条件命中。"""

    comfort_pct: int
    """"跑得舒服"的线（= 合适档上限）。多量化档选档用它，不另写数字。"""

    default_ctx: int
    """默认上下文档（界面高亮那一行）。"""

    def label(self, pct) -> str: ...

    def need_bytes(self, weight, arch, ctx): ...

    def curve(self, weight, arch): ...

    def max_ctx_human(self, max_ctx) -> str: ...

    def machine_fit(self, nbytes): ...
