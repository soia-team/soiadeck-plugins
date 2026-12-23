from __future__ import annotations

from typing import Protocol


class HardwareProfilePort(Protocol):
    platform: str
    """`sys.platform`：darwin / linux / win32。"""

    supported: bool
    """判定是否支持当前平台（目前只有 macOS）。"""

    unsupported_note: str
    """不支持时照实说的那句话——不给判定，不是给 0。"""

    def chip(self) -> str: ...

    def total_mem(self) -> int: ...

    def gpu_limit(self) -> dict: ...

    def is_apple_silicon(self) -> bool:
        """Return True on macOS Apple Silicon (arm64)."""
        ...

    def homebrew_prefix(self) -> str | None:
        """Return the active or architecture-default Homebrew prefix, or None."""
        ...

    def machine_key(self) -> str: ...

    def human_size(self, nbytes) -> str: ...

    def invalidate(self) -> None: ...
