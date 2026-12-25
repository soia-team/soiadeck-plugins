"""Single-flight refresh gate with a minimum interval and timeout cleanup."""

from __future__ import annotations

import copy
import threading
import time
from collections.abc import Callable
from typing import Any


class RefreshTimeoutError(TimeoutError):
    """The shared refresh did not finish before its caller wait deadline."""


class RefreshGate:
    """Run at most one refresh at a time and share its result with waiters.

    A successful result is reused for ``min_interval_s``. Failures and caller
    timeouts drop the in-progress slot so a later request can retry instead of
    leaving an operation stuck as running.
    """

    def __init__(
        self,
        name: str,
        *,
        min_interval_s: float = 1.0,
        timeout_s: float = 20.0,
    ) -> None:
        self._name = name
        self._min_interval_s = max(0.0, float(min_interval_s))
        self._timeout_s = max(0.001, float(timeout_s))
        self._lock = threading.Lock()
        self._flight: dict[str, Any] | None = None
        self._last_result: Any = None
        self._last_ok: float | None = None

    @staticmethod
    def _copy(value: Any) -> Any:
        try:
            return copy.deepcopy(value)
        except Exception:  # noqa: BLE001 result stays usable when not deepcopy-able
            return value

    def invalidate(self) -> None:
        """Drop the cached last result so the next call re-runs ``fn``."""
        with self._lock:
            self._last_result = None
            self._last_ok = None

    def run(self, fn: Callable[[], Any], *, timeout_s: float | None = None) -> Any:
        wait_s = self._timeout_s if timeout_s is None else max(0.001, float(timeout_s))
        with self._lock:
            flight = self._flight
            if flight is None:
                now = time.monotonic()
                if (
                    self._last_result is not None
                    and self._last_ok is not None
                    and (now - self._last_ok) < self._min_interval_s
                ):
                    return self._copy(self._last_result)
                flight = {
                    "event": threading.Event(),
                    "result": None,
                    "error": None,
                }
                self._flight = flight
                worker = threading.Thread(
                    target=self._run_worker,
                    args=(flight, fn),
                    name=f"local-llm-refresh-{self._name}",
                    daemon=True,
                )
                worker.start()
        event = flight["event"]
        if not event.wait(wait_s):
            with self._lock:
                if self._flight is flight:
                    self._flight = None
                    self._last_ok = None
            raise RefreshTimeoutError(f"{self._name} refresh timed out after {wait_s}s")
        error = flight["error"]
        if error is not None:
            raise error
        return self._copy(flight["result"])

    def _run_worker(self, flight: dict[str, Any], fn: Callable[[], Any]) -> None:
        result: Any = None
        error: BaseException | None = None
        try:
            result = fn()
        except BaseException as exc:  # noqa: BLE001 propagate the same failure to waiters
            error = exc
        with self._lock:
            if self._flight is not flight:
                return
            flight["result"] = result
            flight["error"] = error
            if error is not None:
                self._last_result = None
                self._last_ok = None
            else:
                self._last_result = result
                self._last_ok = time.monotonic()
            self._flight = None
            flight["event"].set()
