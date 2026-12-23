from __future__ import annotations

PUBLIC_FIELDS = (
    "task_id",
    "id",
    "source",
    "dir",
    "target",
    "state",
    "downloader",
    "files_total",
    "files_done",
    "bytes_total",
    "bytes_done",
    "speed_bps",
    "eta_seconds",
    "error",
    "error_code",
    "started_at",
    "finished_at",
)


def task_public(t):
    return {k: t.get(k) for k in PUBLIC_FIELDS}
