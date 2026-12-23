"""Single-flight background coordinator for model catalog and config refresh."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from ..domain.log_sanitization import sanitize_log_text

_LOG = logging.getLogger("local_llm.runtime.rescan")


class RescanCoordinator:
    """Coalesces concurrent rescan requests into one active background run."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._runner: Callable[[], None] | None = None
        self._active_event: threading.Event | None = None
        self._state: dict[str, object] = {
            "state": "idle",
            "started_at": None,
            "finished_at": None,
            "error": None,
        }

    def bind(self, runner: Callable[[], None]) -> None:
        """Register the unified refresh callable owned by the runtime service."""
        with self._lock:
            self._runner = runner

    def is_bound(self) -> bool:
        with self._lock:
            return self._runner is not None

    def status(self) -> dict[str, object]:
        with self._lock:
            return dict(self._state)

    def trigger(
        self, runner: Callable[[], None] | None = None, *, wait: bool = False
    ) -> dict[str, object]:
        """Start a background refresh if idle, or wait and rerun for sync callers."""
        while True:
            wait_event: threading.Event | None = None
            target: Callable[[], None] | None = None
            run_event: threading.Event | None = None
            with self._lock:
                if runner is not None:
                    self._runner = runner
                target = self._runner
                if target is None:
                    return dict(self._state)
                if self._active_event is not None:
                    if not wait:
                        return dict(self._state)
                    wait_event = self._active_event
                else:
                    run_event = threading.Event()
                    self._active_event = run_event
                    self._state = {
                        "state": "running",
                        "started_at": int(time.time()),
                        "finished_at": None,
                        "error": None,
                    }
            if wait_event is not None:
                wait_event.wait()
                continue
            assert run_event is not None
            _LOG.info("rescan_started wait=%s", wait)
            if wait:
                self._execute(target, run_event)
                return self.status()
            threading.Thread(
                target=self._execute,
                args=(target, run_event),
                name="soiadeck-llm-rescan",
                daemon=True,
            ).start()
            return self.status()

    def trigger_bound(self, *, wait: bool = True) -> bool | None:
        """Run the currently bound refresh callable; return None if unbound."""
        if not self.is_bound():
            return None
        state = self.trigger(wait=wait)
        return state.get("state") == "done"

    def _execute(self, target: Callable[[], None], event: threading.Event) -> None:
        error_text: str | None = None
        try:
            target()
        except Exception as exc:  # noqa: BLE001 - surface failure without crashing thread
            error_text = sanitize_log_text(f"{type(exc).__name__}: {exc}", limit=240)
            _LOG.error("rescan_failed error=%s", error_text)
        else:
            _LOG.info("rescan_completed")
        finally:
            with self._lock:
                self._state = {
                    "state": "error" if error_text else "done",
                    "started_at": self._state.get("started_at"),
                    "finished_at": int(time.time()),
                    "error": error_text,
                }
                if self._active_event is event:
                    self._active_event = None
            event.set()


_SHARED_COORDINATOR = RescanCoordinator()


def shared_rescan_coordinator() -> RescanCoordinator:
    """Return the process-wide single-flight rescan coordinator."""
    return _SHARED_COORDINATOR
