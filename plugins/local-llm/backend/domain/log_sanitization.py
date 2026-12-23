"""Log-field sanitizer for repository ids, errors and paths."""

from __future__ import annotations

from ..redaction import redact_line


def sanitize_log_text(value: object, *, limit: int = 400) -> str:
    """Return single-line text with credentials and home paths redacted."""
    return redact_line(value, limit=limit)
