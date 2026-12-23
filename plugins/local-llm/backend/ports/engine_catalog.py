from __future__ import annotations

from typing import Protocol
from collections.abc import Sequence


class EngineCatalogPort(Protocol):
    execs: Sequence[tuple]
    """`ENGINE_EXECS`：(引擎名, 候选可执行名元组) 的有序表。"""

    meta: dict
    """`ENGINE_META`：引擎名 → {manager, package, formats, desc, home, alt}。"""

    base_tools: Sequence[tuple]
    """`BASE_TOOLS`：(键, 可执行名, 用途, 拿不到时的出路) 的有序表。"""

    op_timeout: int
    """`ENGINE_OP_TIMEOUT`：装/卸引擎命令的超时秒数。"""
