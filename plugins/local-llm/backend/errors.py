"""One error type for every refused request, and its wire form."""

from __future__ import annotations

from typing import Any

_STATUS = {
    "request.invalid_query": 400,
    "request.invalid_body": 400,
    "resource.not_found": 404,
    "conflict.capability_unavailable": 409,
    "storage.control_unavailable": 503,
    "dependency.provider_unhealthy": 503,
    "permission.capability_denied": 403,
    "internal.error": 500,
}
_RETRYABLE = frozenset({"storage.control_unavailable", "dependency.provider_unhealthy"})


class ApiError(Exception):
    """A refusal with a registered code; ``details.reason`` carries the finer code."""

    def __init__(self, code: str, message: str, **details: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = {key: value for key, value in details.items() if value is not None}
        self.status = _STATUS[code]

    def body(self, request_id: str) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message_key": f"errors.{self.code}",
                "message": self.message,
                "request_id": request_id,
                "retryable": self.code in _RETRYABLE,
                "details": self.details,
                "causes": [],
            },
        }
