from __future__ import annotations

def blocked_row(name, reason):
    return {
        "name": name,
        "path": None,
        "size_bytes": None,
        "size_human": None,
        "files": 0,
        "running": None,
        "installed_at": None,
        "state": "unknown",
        "blocked_reason": reason,
    }


def local_row(*, name, path, total, files, state, blocked_reason, mtime, human_size):
    running = (
        True
        if state in ("running", "referenced")
        else False
        if state == "stopped"
        else None
    )
    return {
        "name": name,
        "path": path,
        "size_bytes": total or None,
        "size_human": human_size(total) if total else None,
        "files": files,
        "running": running,
        "installed_at": mtime,
        "state": state,
        "blocked_reason": blocked_reason,
    }
