from __future__ import annotations

import threading
import time

MARKET_TASK_KEEP = 20


class TaskStoreAdapter:
    def __init__(self, keep=MARKET_TASK_KEEP):
        self._keep = keep
        self._tasks = {}  # task_id -> task dict
        self._lock = threading.Lock()
        self._seq = [0]

    @property
    def lock(self):
        return self._lock

    @property
    def raw(self):
        return self._tasks

    def next_id(self):
        self._seq[0] += 1
        return f"mk_{int(time.time())}_{self._seq[0]}"

    def values(self):
        return self._tasks.values()

    def snapshot(self):
        with self._lock:
            return list(self._tasks.values())

    def add(self, task):
        self._tasks[task["task_id"]] = task
        self.prune()

    def prune(self):
        ended = [
            t
            for t in self._tasks.values()
            if t["state"] in ("done", "failed", "cancelled")
        ]
        ended.sort(key=lambda t: t["finished_at"] or 0)
        for t in ended[: max(0, len(ended) - self._keep)]:
            self._tasks.pop(t["task_id"], None)
