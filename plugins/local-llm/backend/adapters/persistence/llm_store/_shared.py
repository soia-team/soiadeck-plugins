"""Shared wire conversion and existing unavailable-default guards."""

from __future__ import annotations

import functools

from .schema import LlmStoreError


def _int(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _rows(cur) -> list:
    return [dict(r) for r in cur]


def _guarded(default):

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *args, **kwargs):
            try:
                if self._startup_error is not None:
                    raise LlmStoreError(self._startup_error)
                return fn(self, *args, **kwargs)
            except Exception as e:  # noqa: BLE001
                self._log(fn.__name__, e)
                return default() if callable(default) else default

        return wrapper

    return deco
