from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

MODEL_GATE_HELD_HEADER = "X-SoiaDeck-Model-Gate"
MODEL_GATE_HELD_VALUE = "console-held"


def gate_held(headers) -> bool:
    return (headers.get(MODEL_GATE_HELD_HEADER) or "").strip() == MODEL_GATE_HELD_VALUE


class LocalInferenceHttpError(Exception):
    def __init__(self, status: int, detail: str = "") -> None:
        super().__init__(f"HTTP {status}: {detail}".strip())
        self.status = status
        self.detail = detail


class LocalInferenceResponsePort(Protocol):
    status: int

    def read(self, size: int = -1) -> bytes: ...

    def read1(self, size: int = -1) -> bytes: ...

    def close(self) -> None: ...

    def __iter__(self) -> Iterator[bytes]: ...


class LocalInferenceHttpPort(Protocol):
    def open_chat_upstream(
        self, url, payload, *, token=None, timeout, extra_headers=None
    ) -> LocalInferenceResponsePort: ...

    def open_model_probe(
        self, url, payload, *, timeout
    ) -> LocalInferenceResponsePort: ...

    def probe_json(
        self, url: str, *, timeout: float = 0.5
    ) -> tuple[int | None, dict | None]:
        """Read-only GET against a local inference endpoint returning (status, json_dict)."""
        ...
