"""Safe read-only command runner using shell=False and an explicit allowlist."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence

_STRIPPED_ENV_KEYS = frozenset({"PLUGIN_PROXY_TOKEN"})


def _sanitized_child_env() -> dict[str, str]:
    return {
        key: value
        for key, value in os.environ.items()
        if key not in _STRIPPED_ENV_KEYS and not key.startswith("SOIADECK_") and not key.endswith("_PROXY_TOKEN")
    }

ALLOWED_COMMANDS = frozenset({
    "route",
    "/sbin/route",
    "netstat",
    "/usr/sbin/netstat",
    "curl",
    "/usr/bin/curl",
    "nettop",
    "/usr/bin/nettop",
    "ps",
    "/bin/ps",
})


class CommandRunner:
    """Execute allowlisted read-only OS probes without invoking a shell."""

    def run_rc(self, cmd: Sequence[str], *, timeout: float = 10.0) -> tuple[int, str]:
        args = [str(item) for item in cmd]
        if not args or args[0] not in ALLOWED_COMMANDS:
            raise ValueError(f"disallowed command: {args[0] if args else '<empty>'}")
        try:
            proc = subprocess.run(
                args,
                shell=False,
                env=_sanitized_child_env(),
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, f"{type(exc).__name__}: {exc}"
        combined = (proc.stdout or "") + (proc.stderr or "")
        return int(proc.returncode), combined

    def run(self, cmd: Sequence[str], *, timeout: float = 10.0) -> str:
        rc, out = self.run_rc(cmd, timeout=timeout)
        if rc != 0:
            raise RuntimeError(f"command failed rc={rc}: {cmd[0]}")
        return out
