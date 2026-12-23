"""Errors in the shape OpenAI clients expect, with the platform's stable fields added."""

from __future__ import annotations

from typing import Any

_TYPES = {
    "auth": "authentication_error",
    "permission": "permission_error",
    "rate_limit": "rate_limit_error",
    "request": "invalid_request_error",
    "conflict": "conflict_error",
}


class GatewayError(Exception):
    def __init__(
        self,
        code: str,
        status: int,
        message: str,
        *,
        retryable: bool = False,
        param: str | None = None,
        **details: Any,
    ):
        super().__init__(code)
        self.code, self.status, self.message = code, status, message
        self.retryable, self.param, self.details = retryable, param, details

    def body(self, request_id: str) -> dict:
        owner = "local-llm.error." if self.code.startswith("provider.") else "errors."
        return {
            "error": {
                "message": self.message,
                "type": _TYPES.get(self.code.partition(".")[0], "server_error"),
                "param": self.param,
                "code": self.code,
                "message_key": owner + self.code,
                "request_id": request_id,
                "retryable": self.retryable,
                "details": self.details,
                "causes": [],
            }
        }


def host_unavailable() -> GatewayError:
    return GatewayError(
        "storage.control_unavailable", 503, "The host cannot admit requests right now", retryable=True
    )
