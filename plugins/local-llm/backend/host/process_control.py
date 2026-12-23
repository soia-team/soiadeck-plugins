"""End a helper this process started, through the handle it still holds."""

from __future__ import annotations

import os
import signal
import subprocess

_TERM_WAIT_S = 5


def end_child(process: subprocess.Popen) -> None:
    """Stop a child that leads its own group.

    Until we collect its exit status the system cannot give its number to anyone else,
    so the group is certainly ours; once it has been collected nothing is signalled.
    """
    for signum in (signal.SIGTERM, signal.SIGKILL):
        if process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signum)
        except OSError:
            process.send_signal(signum)
        try:
            process.wait(timeout=_TERM_WAIT_S)
        except subprocess.TimeoutExpired:
            continue
