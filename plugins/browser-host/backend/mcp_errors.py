"""Structured MCP and takeover error types for browser-host P1-3."""

from __future__ import annotations

import json
from typing import Any


class BrowserToolError(RuntimeError):
    """Structured tool error mapped directly into MCP structuredContent.error."""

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

    def to_error_object(self) -> dict[str, Any]:
        """Serialize the structured error envelope without secrets or raw page data."""
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "details": dict(self.details),
        }

    def to_mcp_result(self) -> dict[str, Any]:
        """Serialize as an MCP tools/call result payload with isError=True."""
        err = self.to_error_object()
        return {
            "content": [{"type": "text", "text": json.dumps({"error": err}, ensure_ascii=False)}],
            "structuredContent": {"error": err},
            "isError": True,
        }
