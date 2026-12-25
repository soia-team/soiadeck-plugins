from __future__ import annotations

import os

from .core import _LlmStoreCore
from .history import HistoryMixin
from .market import MarketMixin
from .model_runtime import ModelRuntimeMixin
from .retention import RetentionMixin
from .schema import LlmStoreError

DATABASE_NAME = "plugin.db"


class LlmStoreAdapter(ModelRuntimeMixin, HistoryMixin, MarketMixin, RetentionMixin, _LlmStoreCore):
    """Every table of the plugin database behind one object."""


_store: LlmStoreAdapter | None = None


def install_store(db_path: str | os.PathLike[str]) -> LlmStoreAdapter:
    global _store
    _store = LlmStoreAdapter(db_path)
    return _store


def default_store() -> LlmStoreAdapter:
    if _store is None:
        raise LlmStoreError("not_opened")
    return _store


__all__ = ["LlmStoreAdapter", "LlmStoreError", "default_store", "install_store"]
