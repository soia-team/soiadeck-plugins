"""Read-only access to model files and to the logs of model services."""

from __future__ import annotations

import glob
import json
import os
import re

from ..redaction import redact
from ..runtime_context import current
from .commands import run
from .hardware import du_size

_REQUEST = re.compile(r'"?(POST|GET|PUT|DELETE) /')
_LOG_NOT_FOUND = "未找到包含该模型名的服务日志（模型可能从未启动过，或日志已清理）"


class AssetFilesystemAdapter:
    def list_dir(self, path):
        return os.listdir(path)

    def is_dir(self, path):
        return os.path.isdir(path)

    def is_file(self, path):
        return os.path.isfile(path)

    def mtime(self, path):
        try:
            return os.path.getmtime(path)
        except OSError:
            return 0.0

    def read_json(self, path):
        try:
            with open(path, encoding="utf-8") as handle:
                document = json.load(handle)
        except (OSError, ValueError):
            return {}
        return document if isinstance(document, dict) else {}

    def read_text(self, path):
        try:
            with open(path, encoding="utf-8", errors="ignore") as handle:
                return handle.read()
        except OSError:
            return ""

    def getsize(self, path):
        try:
            return os.path.getsize(path)
        except OSError:
            return None

    def walk_file_count(self, path):
        files = shards = 0
        for _root, _dirs, names in os.walk(path):
            files += len(names)
            shards += sum(1 for name in names if name.endswith(".safetensors"))
        return files, shards

    def du_size(self, path):
        return du_size(path)

    def has_download_marker(self, path, fmt):
        if os.path.isdir(path):
            return bool(glob.glob(os.path.join(glob.escape(path), "*.aria2"))) or os.path.isfile(path + ".aria2")
        if fmt == "GGUF":
            return os.path.isfile(path + ".aria2")
        return False

    def read_head(self, path, max_bytes=1 << 20):
        try:
            with open(path, "rb") as handle:
                return handle.read(max_bytes)
        except OSError:
            return b""

    def list_gguf_files(self, path):
        found = []
        for root, _dirs, names in os.walk(path):
            for name in sorted(names):
                if name.lower().endswith(".gguf"):
                    full = os.path.join(root, name)
                    found.append(
                        {"name": os.path.relpath(full, path), "path": full, "size": self.getsize(full) or 0}
                    )
        return found


def service_logs() -> list[str]:
    """Log files below the model log directory; a link that leads outside is skipped."""
    configured = current().model_logs_dir
    if not configured or not os.path.isdir(configured):
        return []
    root = os.path.realpath(configured)
    found = set()
    for folder, _dirs, names in os.walk(root, followlinks=False):
        for name in names:
            real = os.path.realpath(os.path.join(folder, name))
            if name.endswith(".log") and real.startswith(root + os.sep) and os.path.isfile(real):
                found.add(real)
    return sorted(found)


class ModelDetailLogAdapter:
    def find_log(self, model_row):
        stem = os.path.basename(model_row["name"]).removesuffix(".gguf")
        candidates = service_logs()
        if candidates:
            hits = run(["grep", "-l", "-F", "--", stem, *candidates], timeout=10).splitlines()
            matches = [path for path in hits if path in candidates]
            if matches:
                return max(matches, key=os.path.getmtime), None
        return None, _LOG_NOT_FOUND

    def tail(self, path, lines):
        return redact(run(["tail", "-n", str(int(lines)), path], timeout=10))

    def recent_requests(self, path):
        out = run(["tail", "-n", "2000", path], timeout=10)
        return [redact(line.strip()[:300]) for line in out.splitlines() if _REQUEST.search(line)][-20:]
