from __future__ import annotations

import re

_ANSI_ERASE = re.compile(r"\x1b\[\d*[DKJG]")
_ANSI_OTHER = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][AB012]")


def clean_terminal_text(text: str | None) -> str:
    lines = []
    for raw in (text or "").splitlines():
        s = _ANSI_ERASE.sub("\r", raw)
        s = _ANSI_OTHER.sub("", s)
        lines.append(s.split("\r")[-1].rstrip())
    return "\n".join(lines)
