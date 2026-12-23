"""Read-only interface routing and byte counter probes."""

from __future__ import annotations

import re

from .command_runner import CommandRunner


def default_iface(runner: CommandRunner) -> str | None:
    """Return the active default-route interface name."""
    out = runner.run(["/sbin/route", "-n", "get", "default"], timeout=5.0)
    match = re.search(r"^\s*interface:\s*(\S+)", out, re.M)
    return match.group(1) if match else None


def iface_counters(runner: CommandRunner, iface: str) -> tuple[int, int] | None:
    """Parse netstat -ibn <Link#N> row into cumulative (bytes_in, bytes_out)."""
    out = runner.run(["/usr/sbin/netstat", "-ibn", "-I", iface], timeout=5.0)
    for line in out.splitlines():
        if "<Link#" not in line:
            continue
        fields = line.split()
        if len(fields) < 8 or fields[0] != iface:
            continue
        try:
            # Index from the tail because the Address column is optional.
            return int(fields[-5]), int(fields[-2])
        except ValueError:
            return None
    return None
