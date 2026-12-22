"""Read-only outbound HTTP HEAD connectivity probes."""

from __future__ import annotations

import re
from typing import Any

from .command_runner import CommandRunner

NET_PROBE_TARGETS: tuple[dict[str, str], ...] = (
    {"name": "Baidu (direct CN)", "url": "https://www.baidu.com"},
    {"name": "Aliyun (direct CN)", "url": "https://www.aliyun.com"},
    {"name": "Cloudflare (direct global)", "url": "https://1.1.1.1"},
    {"name": "GitHub API (global)", "url": "https://api.github.com"},
    {"name": "Anthropic API (global)", "url": "https://api.anthropic.com"},
    {"name": "Google (proxy)", "url": "https://www.google.com"},
)


def probe_one(runner: CommandRunner, target: dict[str, str]) -> dict[str, Any]:
    """Send a HEAD request with curl and treat any HTTP status as reachable."""
    rc, out = runner.run_rc(
        [
            "curl",
            "-sS",
            "-I",
            "-o",
            "/dev/null",
            "-w",
            "%{http_code} %{time_starttransfer}\n",
            "--max-time",
            "5",
            target["url"],
        ],
        timeout=9.0,
    )
    parts = out.split()
    code = parts[0] if parts else ""
    try:
        ms: int | None = round(float(parts[1]) * 1000)
    except (IndexError, ValueError):
        ms = None
    ok = rc == 0 and code.isdigit() and code != "000"
    err_match = re.search(r"curl:\s*\(\d+\)\s*(.*)", out)
    err = None
    if not ok:
        raw_err = err_match.group(1).strip() if err_match else " ".join(out.split())
        err = (raw_err[:160] if raw_err else f"curl exit {rc}")
    return {
        "name": target["name"],
        "url": target["url"],
        "ok": ok,
        "ms": ms if (ms is not None and ms > 0) else None,
        "http_status": int(code) if (code.isdigit() and code != "000") else None,
        "error": err,
    }
