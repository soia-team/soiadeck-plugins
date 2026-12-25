from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class FitCalculatorPort(Protocol):
    tiers: Sequence[tuple]
    """Ordered (percent limit or None, verdict code) pairs; the last always matches."""

    comfort_pct: int
    """Upper limit of the comfortable range."""

    default_ctx: int
    """Context size a page highlights."""

    def label(self, pct) -> str: ...

    def need_bytes(self, weight, arch, ctx): ...

    def curve(self, weight, arch): ...

    def max_ctx_human(self, max_ctx) -> str: ...

    def machine_fit(self, nbytes): ...
