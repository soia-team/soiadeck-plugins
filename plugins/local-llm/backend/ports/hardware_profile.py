from __future__ import annotations

from typing import Protocol

from ..messages import Message


class HardwareProfilePort(Protocol):
    platform: str
    """``sys.platform``."""

    supported: bool
    """Whether fit verdicts are supported on this platform."""

    unsupported_note: Message
    """Why no verdict is given on an unsupported platform."""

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
