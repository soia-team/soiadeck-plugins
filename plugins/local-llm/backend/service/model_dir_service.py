from __future__ import annotations

import os
import re
import stat

from ..messages import Message


def _refused(code: str, name: str) -> tuple[None, str, Message]:
    return None, code, Message(f"uninstall.{code}", name=name)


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
                return _refused("nested_name", name)
            return _refused("invalid_name", name)
        try:
            configured = self.dirs()
        except Exception:  # noqa: BLE001
            return _refused("roots_unknown", name)

        roots = []
        for value in configured:
            if not isinstance(value, str) or not os.path.isabs(value):
                return _refused("roots_unknown", name)
            try:
                root = os.path.realpath(value)
            except (OSError, ValueError):
                return _refused("roots_unknown", name)
            if not os.path.isabs(root):
                return _refused("roots_unknown", name)
            if root not in roots:
                roots.append(root)

        matches = []
        for root in roots:
            candidate = os.path.join(root, name)
            try:
                if not os.path.lexists(candidate):
                    continue
                if os.path.islink(candidate):
                    return _refused("symlink", name)
                current = os.stat(candidate, follow_symlinks=False)
                if not stat.S_ISDIR(current.st_mode):
                    return _refused("not_directory", name)
                real = os.path.realpath(candidate)
            except (OSError, ValueError):
                return _refused("path_unknown", name)
            if not os.path.isabs(real) or os.path.dirname(real) != root:
                return _refused("out_of_bounds", name)
            if self._nested_container(real) or name == "gguf":
                return _refused("nested_container", name)
            if not self._paths.is_model_dir(real) and not self._has_model_files(real):
                return _refused("not_model", name)
            matches.append(
                {
                    "path": real,
                    "root": root,
                    "st_dev": current.st_dev,
                    "st_ino": current.st_ino,
                }
            )

        if not matches:
            return _refused("not_found", name)
        if len(matches) != 1:
            return _refused("ambiguous", name)
        return matches[0], None, None

    def _nested_container(self, path):
        if self._paths.is_model_dir(path):
            return False
        try:
            return bool(self._paths.models_under(path))
        except OSError:
            return False

    @staticmethod
    def _has_model_files(path):
        """An interrupted or damaged model still counts; an ordinary folder does not."""
        try:
            names = os.listdir(path)
        except OSError:
            return False
        return "config.json" in names or any(item.endswith((".aria2", ".safetensors", ".gguf")) for item in names)

    def local_dir(self, name):
        target, _code, _reason = self.local_target(name)
        return target["path"] if target else None

    def target_unchanged(self, name, expected):
        current, _code, reason = self.local_target(name)
        if not current:
            return False, reason
        keys = ("path", "root", "st_dev", "st_ino")
        if any(current[key] != expected[key] for key in keys):
            return False, Message("uninstall.changed")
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
