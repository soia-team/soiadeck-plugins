"""Model code-digest calculation boundary for trust_remote_code verification."""

from __future__ import annotations

from typing import Protocol


class ModelCodeDigestError(RuntimeError):
    """Raised when a model directory cannot be safely hashed (fail closed)."""


class ModelCodeDigestPort(Protocol):
    """Port for computing a deterministic content digest over a model directory."""

    def compute(self, model_path: str) -> str:
        """Return ``sha256:<hex>`` or raise ``ModelCodeDigestError``."""
        ...
