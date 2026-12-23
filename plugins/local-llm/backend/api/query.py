"""Strict reading of query strings: one value per name, inside its stated range."""

from __future__ import annotations

from urllib.parse import parse_qsl

from ..errors import ApiError

_MAX_TEXT = 512


class Query:
    def __init__(self, raw: str):
        self._values: dict[str, str] = {}
        try:
            pairs = parse_qsl(raw, keep_blank_values=True, max_num_fields=32, errors="strict")
        except ValueError as exc:
            raise ApiError("request.invalid_query", "The query string is malformed") from exc
        for name, value in pairs:
            if name in self._values:
                raise ApiError("request.invalid_query", f"{name} is given twice", field=name)
            if len(value) > _MAX_TEXT * 64 or "\x00" in value:
                raise ApiError("request.invalid_query", f"{name} is not valid", field=name)
            self._values[name] = value

    def text(self, name: str, default: str = "", *, limit: int = _MAX_TEXT) -> str:
        value = self._values.get(name, "").strip()
        if len(value) > limit:
            raise ApiError("request.invalid_query", f"{name} is too long", field=name)
        return value or default

    def required(self, name: str) -> str:
        value = self.text(name)
        if not value:
            raise ApiError("request.invalid_query", f"{name} is required", field=name)
        return value

    def flag(self, name: str) -> bool:
        value = self.text(name).lower()
        if value not in ("", "0", "1", "true", "false"):
            raise ApiError("request.invalid_query", f"{name} must be 0 or 1", field=name)
        return value in ("1", "true")

    def integer(self, name: str, default: int, *, low: int, high: int) -> int:
        raw = self.text(name)
        try:
            value = int(raw) if raw else default
        except ValueError:
            value = low - 1
        if not low <= value <= high:
            raise ApiError("request.invalid_query", f"{name} must be {low}-{high}", field=name)
        return value

    def number(self, name: str, default: float, *, low: float, high: float) -> float:
        raw = self.text(name)
        try:
            value = float(raw) if raw else default
        except ValueError:
            value = low - 1
        if not low <= value <= high:
            raise ApiError("request.invalid_query", f"{name} must be {low:g}-{high:g}", field=name)
        return value

    def choice(self, name: str, allowed: tuple[str, ...], default: str) -> str:
        value = self.text(name, default)
        if value not in allowed:
            raise ApiError(
                "request.invalid_query", f"{name} is not one of the allowed values", field=name, allowed=list(allowed)
            )
        return value
