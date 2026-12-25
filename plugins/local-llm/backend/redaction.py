"""Small redactor for text that reaches logs, the database or a response."""

from __future__ import annotations

import re

from . import runtime_context

_RULES = (
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{6,}"), r"\1 <redacted>"),
    (re.compile(r"\b(?:sk|hf|ghp|gho|ghs|xox[abp])[-_][A-Za-z0-9_-]{8,}"), "<redacted>"),
    (re.compile(r"(?i)([a-z][a-z0-9+.-]*://)[^/\s@]+@"), r"\1<redacted>@"),
    (
        re.compile(
            r"(?i)([\"']?(?:[a-z0-9_-]*(?:token|secret|password|passwd|api[_-]?key|credential)|authorization|cookie)[\"']?\s*[:=]\s*)"
            r"(?:\"[^\"]*\"|'[^']*'|[^\s,;&}]+)"
        ),
        r"\1<redacted>",
    ),
)
_HOME = re.compile(r"/(?:Users|home)/[^/\s\"':]+")


def redact(text: object) -> str:
    out = str(text)
    for pattern, replacement in _RULES:
        out = pattern.sub(replacement, out)
    home = runtime_context.current().user_home
    if len(home) > 1:
        out = out.replace(home, "~")
    return _HOME.sub("~", out)


def redact_line(text: object, *, limit: int = 200) -> str:
    """Redact, collapse to one line and cap the length."""
    return " ".join(redact(text).split())[:limit]
