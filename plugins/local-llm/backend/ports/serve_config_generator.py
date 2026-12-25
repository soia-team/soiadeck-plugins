"""Port for regenerating local model serving configurations."""

from __future__ import annotations

from typing import Protocol


class ServeConfigGeneratorPort(Protocol):
    """Regenerates serve configuration from configured model directories."""

    def generate(self, *, models_dirs=None, force: bool = True) -> dict | None:
        """Scan directories and write models.json when force=True or missing."""
        ...

    def snapshot(self) -> dict | None:
        """Capture current serve config file bytes and presence before mutation."""
        ...

    def restore(self, snapshot: dict | None) -> None:
        """Atomically restore serve config file state captured by snapshot()."""
        ...
