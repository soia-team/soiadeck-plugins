"""Pure-stdlib CDP error types and transport protocol interface."""

from __future__ import annotations

from typing import Any, Callable, Protocol


class CdpTimeoutError(TimeoutError):
    """Raised when a CDP command does not receive a response within timeout."""


class CdpCommandError(RuntimeError):
    """Raised when CDP returns a JSON-RPC error object."""

    def __init__(self, method: str, code: int | None, message: str) -> None:
        super().__init__(f"CDP {method} failed ({code}): {message}")
        self.method = method
        self.code = code


class CdpTransportPort(Protocol):
    """Minimal CDP transport interface shared between the pipe engine and session handlers."""

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        cdp_session_id: str | None = None,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        """Send one CDP JSON-RPC command and await its result."""
        ...

    def subscribe_event(
        self, method: str, callback: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Register an event callback and return an unsubscribe callable."""
        ...
