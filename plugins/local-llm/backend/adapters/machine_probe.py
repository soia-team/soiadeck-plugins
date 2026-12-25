from __future__ import annotations

import os
import re
import shutil


class MachineProbeAdapter:
    def __init__(self, runner, paths):
        self._runner = runner
        self._paths = paths
        self._gpu_cores_cache = [None, False]

    def gpu_cores(self):
        if not self._gpu_cores_cache[1]:
            out = self._runner.run(
                ["system_profiler", "SPDisplaysDataType"], timeout=15
            )
            m = re.search(r"Total Number of Cores:\s*(\d+)", out)
            self._gpu_cores_cache[0] = int(m.group(1)) if m else None
            self._gpu_cores_cache[1] = True
        return self._gpu_cores_cache[0]

    def model_disk_free(self):
        default_dir = self._paths.default_dir()
        target = default_dir if os.path.isdir(default_dir) else self._paths.home()
        try:
            return shutil.disk_usage(target).free
        except OSError:
            return None

    @staticmethod
    def free_bytes(path):
        try:
            st = os.statvfs(path)
            return st.f_bavail * st.f_frsize
        except OSError:
            return None
