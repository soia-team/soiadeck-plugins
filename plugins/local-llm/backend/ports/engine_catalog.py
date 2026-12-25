from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class EngineCatalogPort(Protocol):
    execs: Sequence[tuple]
    """Ordered (engine, candidate program names) pairs."""

    meta: dict
    """Engine to {manager, package, formats, desc, home, alt}; desc and alt are message codes."""

    base_tools: Sequence[tuple]
    """Ordered (key, program, message code of its use, download page) rows."""

    op_timeout: int
    """Seconds one install or uninstall may take."""
