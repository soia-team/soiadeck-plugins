from __future__ import annotations

import os
import shutil

from ..read_models.local_install import blocked_row, local_row

UNINSTALL_BLOCKED_CODE = "provider.model.uninstall_blocked"

_UNINSTALL_WHY = {
    "running": "正在运行或加载，得先停止才能卸载",
    "loading": "正在运行或加载，得先停止才能卸载",
    "referenced": "正被运行中的模型当作草稿模型引用，得先停掉引用它的模型",
    "downloading": "还在下载，得先取消下载才能卸载",
    "unknown": "状态未知，确认不了它没在用；先「重扫目录」拿到确定状态",
}


class MarketUninstallService:
    def __init__(
        self, *, dirs, tasks, cache, models, hardware, process_scan, rescan_sync=None
    ):
        self._dirs = dirs
        self._tasks = tasks
        self._cache = cache
        self._models = models
        self._hw = hardware
        self._proc = process_scan
        self._rescan_sync = rescan_sync

    @staticmethod
    def _blocked_response(reason, *, state, path=None, detail=None, **extra):
        body = {
            "error": UNINSTALL_BLOCKED_CODE,
            "code": UNINSTALL_BLOCKED_CODE,
            "reason": reason,
            "state": state,
            "path": path,
            **extra,
        }
        if detail and detail != reason:
            body["detail"] = detail
        return 409, body

    def active_target_conflict(self, target):
        for task in self._tasks.values():
            if task.get("state") not in ("downloading", "verifying"):
                continue
            task_target = task.get("target")
            if not isinstance(task_target, str) or not os.path.isabs(task_target):
                return task, "活动下载任务的目标路径无法确认"
            try:
                canonical = os.path.realpath(task_target)
            except (OSError, ValueError):
                return task, "活动下载任务的目标路径无法确认"
            if canonical == target:
                return task, _UNINSTALL_WHY["downloading"]
        return None, None

    def local_info(self, rid):
        name = (rid or "").rsplit("/", 1)[-1]
        target, code, target_reason = self._dirs.local_target(name)
        if not target:
            if code == "not_found":
                return None
            return blocked_row(name, target_reason)
        path = target["path"]
        total, files = 0, 0
        for root, _d, names in os.walk(path):
            for n in names:
                try:
                    total += os.path.getsize(os.path.join(root, n))
                    files += 1
                except OSError:
                    continue
        with self._tasks.lock:
            task, blocked_reason = self.active_target_conflict(path)
        if task:
            state = "downloading"
        else:
            aria2, aria2_reason = self._proc.aria2_state(path)
            if aria2 is not False:
                state = "downloading" if aria2 else "unknown"
                blocked_reason = (
                    _UNINSTALL_WHY[state]
                    if aria2
                    else (aria2_reason or _UNINSTALL_WHY["unknown"])
                )
            else:
                state, proc_reason = self._proc.checked_process_state(path)
                blocked_reason = (
                    _UNINSTALL_WHY.get(state) or proc_reason
                    if state != "stopped"
                    else None
                )
        unchanged, drift_reason = self._dirs.target_unchanged(name, target)
        if not unchanged:
            state = "unknown"
            blocked_reason = (
                _UNINSTALL_WHY["unknown"] if not drift_reason else drift_reason
            )
        try:
            mtime = int(os.path.getmtime(path))
        except OSError:
            mtime = None
        return local_row(
            name=name,
            path=path,
            total=total,
            files=files,
            state=state,
            blocked_reason=blocked_reason,
            mtime=mtime,
            human_size=self._hw.human_size,
        )

    def uninstall(self, name):
        target, target_code, target_reason = self._dirs.local_target(name)
        if not target:
            try:
                allowed = self._dirs.dirs()
            except Exception:  # noqa: BLE001
                allowed = []
            if target_code in ("invalid_name", "not_found"):
                return 400, {"error": target_reason, "allowed": allowed}
            return self._blocked_response(
                target_reason, state="unknown", allowed=allowed
            )
        path = target["path"]
        total = self._dirs.dir_bytes(path)
        size = self._hw.human_size(total) if total else "未知大小"

        with self._tasks.lock:
            task, conflict_reason = self.active_target_conflict(path)
            if task:
                return self._blocked_response(
                    _UNINSTALL_WHY["downloading"],
                    state="downloading",
                    path=path,
                    detail=conflict_reason,
                    task_id=task.get("task_id"),
                )
            aria2, aria2_reason = self._proc.aria2_state(path)
            if aria2 is not False:
                blk_state = "downloading" if aria2 else "unknown"
                return self._blocked_response(
                    _UNINSTALL_WHY[blk_state],
                    state=blk_state,
                    path=path,
                    detail=aria2_reason,
                )
            state, state_reason = self._proc.checked_process_state(path)
            if state == "unknown":
                return self._blocked_response(
                    _UNINSTALL_WHY["unknown"],
                    state="unknown",
                    path=path,
                    detail=state_reason,
                )
            if state == "referenced":
                return self._blocked_response(
                    _UNINSTALL_WHY["referenced"],
                    state="referenced",
                    path=path,
                )
            if state != "stopped":
                blk_state = state if state in _UNINSTALL_WHY else "running"
                return self._blocked_response(
                    _UNINSTALL_WHY[blk_state],
                    state=blk_state,
                    path=path,
                )
            unchanged, drift_reason = self._dirs.target_unchanged(name, target)
            if not unchanged:
                return self._blocked_response(
                    _UNINSTALL_WHY["unknown"],
                    state="unknown",
                    path=path,
                    detail=drift_reason,
                )
            try:
                shutil.rmtree(path)
            except OSError as e:
                return 400, {"error": f"删不掉：{e}", "path": path}
        self._cache.clear()
        refreshed = False
        try:
            rescan_ok = self._rescan_sync() if self._rescan_sync is not None else None
            if rescan_ok is None:
                self._models.rescan()
                refreshed = True
            else:
                refreshed = bool(rescan_ok)
        except Exception:  # noqa: BLE001
            pass
        return 200, {"name": name, "path": path, "freed": size, "refreshed": refreshed}
