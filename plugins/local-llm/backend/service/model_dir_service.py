from __future__ import annotations

import os
import re
import stat


class ModelDirService:
    def __init__(self, paths):
        self._paths = paths

    def dirs(self):
        configured = self._paths.configured_dirs()
        if configured is None:
            return list(self._paths.startup_dirs())
        out = []
        for p in configured:
            try:
                out.append(os.path.realpath(str(p)))
            except OSError:
                continue
        return out

    def dir_ok(self, base):
        if not base:
            return None
        try:
            real = os.path.realpath(base)
        except OSError:
            return None
        return real if real in self.dirs() else None

    def installed(self, rid):
        last = rid.rsplit("/", 1)[-1]
        configured = self._paths.configured_dirs()
        dirs = configured if configured is not None else self._paths.startup_dirs()
        for d in dirs:
            try:
                if last in os.listdir(d):
                    return True
            except OSError:
                continue
        return False

    @staticmethod
    def safe_seg(s):
        s = (s or "").replace("/", "__")
        return re.sub(r"[^A-Za-z0-9._-]", "_", s).strip("._-") or "model"

    @classmethod
    def repo_name(cls, rid):
        return cls.safe_seg((rid or "").split("/")[-1])

    @staticmethod
    def safe_rel(name):
        if not name or name.startswith("/") or "\\" in name:
            return None
        parts = [p for p in name.split("/") if p not in ("", ".")]
        if not parts or any(p == ".." for p in parts):
            return None
        return "/".join(parts)

    def local_target(self, name):
        if not name or "/" in name or "\\" in name or name in (".", ".."):
            if name and "/" in name:
                return (
                    None,
                    "nested_name",
                    f"「{name}」是嵌套布局里的模型名（发布者/模型）。"
                    "安装和卸载只认受管模型目录的直接子目录，"
                    "这个模型在发布者目录下面，不受这里管理——"
                    "要动它请用把它下下来的那个工具",
                )
            return None, "invalid_name", "模型名称不合法"
        try:
            configured = self.dirs()
        except Exception:  # noqa: BLE001
            return None, "roots_unknown", "无法确认受管模型目录"

        roots = []
        for value in configured:
            if not isinstance(value, str) or not os.path.isabs(value):
                return None, "roots_unknown", "受管模型目录不是绝对路径"
            try:
                root = os.path.realpath(value)
            except (OSError, ValueError):
                return None, "roots_unknown", "无法确认受管模型目录"
            if not os.path.isabs(root):
                return None, "roots_unknown", "受管模型目录不是绝对路径"
            if root not in roots:
                roots.append(root)

        matches = []
        for root in roots:
            candidate = os.path.join(root, name)
            try:
                if not os.path.lexists(candidate):
                    continue
                if os.path.islink(candidate):
                    return None, "symlink", f"{name} 是符号链接，拒绝卸载"
                current = os.stat(candidate, follow_symlinks=False)
                if not stat.S_ISDIR(current.st_mode):
                    return None, "not_directory", f"{name} 不是可卸载的模型目录"
                real = os.path.realpath(candidate)
            except (OSError, ValueError):
                return None, "path_unknown", f"无法确认 {name} 的目录状态"
            if not os.path.isabs(real) or os.path.dirname(real) != root:
                return None, "out_of_bounds", f"{name} 的真实路径越出受管模型目录"
            if self._nested_container(real):
                return (
                    None,
                    "nested_container",
                    f"{name} 不是模型目录，而是装着嵌套模型的发布者目录"
                    "（它下面还有一层 发布者/模型）。卸载它会把里面所有模型一起删掉，"
                    "拒绝——要清哪一个模型，请到它下面那一层去动",
                )
            matches.append(
                {
                    "path": real,
                    "root": root,
                    "st_dev": current.st_dev,
                    "st_ino": current.st_ino,
                }
            )

        if not matches:
            return None, "not_found", f"在模型目录里找不到叫「{name}」的模型"
        if len(matches) != 1:
            return None, "ambiguous", f"多个受管模型目录里都存在 {name}，拒绝卸载"
        return matches[0], None, None

    def _nested_container(self, path):
        if self._paths.is_model_dir(path):
            return False
        try:
            return bool(self._paths.models_under(path))
        except OSError:
            return False

    def local_dir(self, name):
        target, _code, _reason = self.local_target(name)
        return target["path"] if target else None

    def target_unchanged(self, name, expected):
        current, _code, reason = self.local_target(name)
        if not current:
            return False, reason
        keys = ("path", "root", "st_dev", "st_ino")
        if any(current[key] != expected[key] for key in keys):
            return False, "模型目录在卸载检查期间发生变化"
        return True, None

    @staticmethod
    def dir_bytes(path):
        total = 0
        for root, _dirs, names in os.walk(path):
            for n in names:
                try:
                    total += os.path.getsize(os.path.join(root, n))
                except OSError:
                    continue
        return total

    def models_dirs_rows(self):
        dirs = self._paths.configured_dirs() or []
        out = []
        for d in dirs:
            entry = {"path": d, "free_bytes": None, "writable": None}
            try:
                st = os.statvfs(d)
                entry["free_bytes"] = st.f_bavail * st.f_frsize
            except OSError:
                pass
            try:
                entry["writable"] = os.access(d, os.W_OK)
            except OSError:
                pass
            out.append(entry)
        return out
