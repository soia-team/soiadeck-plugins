"""Structured error codes and exception type for browser-host."""

from __future__ import annotations

from typing import Any


class BrowserEngineError(RuntimeError):
    """Structured error carrying a stable code safe for callers and logs."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = dict(details or {})

    def to_payload(self) -> dict[str, Any]:
        """Serialize error payload without sensitive URLs, tokens, or local paths."""
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.retryable,
                "details": dict(self.details),
            }
        }
