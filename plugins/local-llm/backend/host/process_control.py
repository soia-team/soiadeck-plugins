"""Stop a download helper this process started; it always runs in its own process group."""

from __future__ import annotations

import os
import signal


class ProcessControlAdapter:
    @staticmethod
    def terminate_group(pid: int) -> bool:
        try:
            if os.getpgid(pid) != pid:
                return False
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            return False
        return True
