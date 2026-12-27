"""Structured errors for HTTP responses and MCP tool results."""

from __future__ import annotations

import json
from typing import Any


class SimulatorError(RuntimeError):
    """Structured error carrying a stable error code and HTTP status."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        retryable: bool = False,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = int(http_status)
        self.retryable = bool(retryable)
        self.details = dict(details or {})

    def to_error_object(self) -> dict[str, Any]:
        """Serialize the structured error envelope without secrets."""
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "details": dict(self.details),
        }

    def to_http_payload(self) -> dict[str, Any]:
        """Serialize HTTP error envelope with top-level code for clients."""
        err = self.to_error_object()
        return {"code": self.code, "error": err, "details": dict(self.details)}

    def to_mcp_result(self) -> dict[str, Any]:
        """Serialize as an MCP tools/call result payload with isError=True."""
        err = self.to_error_object()
        return {
            "content": [{"type": "text", "text": json.dumps({"error": err}, ensure_ascii=False)}],
            "structuredContent": {"error": err},
            "isError": True,
        }
