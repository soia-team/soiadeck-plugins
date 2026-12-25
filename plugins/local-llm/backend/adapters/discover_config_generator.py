"""Adapter that delegates model config regeneration to discover.generate()."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from ..runtime_context import current
from . import discover


class DiscoverConfigGeneratorAdapter:
    """Implements ServeConfigGeneratorPort from the directory scan."""

    def generate(self, *, models_dirs=None, force: bool = True) -> dict | None:
        return discover.generate(force=force, models_dirs=models_dirs)

    def snapshot(self) -> dict | None:
        """Capture models.json presence, raw bytes, and mode before regeneration."""
        conf_path = current().models_conf
        if not conf_path.exists():
            return {"path": str(conf_path), "existed": False}
        return {
            "path": str(conf_path),
            "existed": True,
            "content": conf_path.read_bytes(),
            "mode": conf_path.stat().st_mode & 0o777,
        }

    def restore(self, snapshot: dict | None) -> None:
        """Atomically restore models.json to the captured pre-apply snapshot."""
        if not isinstance(snapshot, dict) or not snapshot.get("path"):
            return
        conf_path = Path(str(snapshot["path"]))
        if not snapshot.get("existed"):
            if conf_path.exists():
                conf_path.unlink()
            return
        conf_path.parent.mkdir(parents=True, exist_ok=True)
        prev_mtime_ns = None
        try:
            prev_mtime_ns = conf_path.stat().st_mtime_ns
        except OSError:
            pass
        fd, tmp_name = tempfile.mkstemp(
            prefix=".models-rb-", suffix=".tmp", dir=str(conf_path.parent)
        )
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(bytes(snapshot["content"]))
            os.chmod(tmp_name, int(snapshot.get("mode") or 0o644))
            os.replace(tmp_name, conf_path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        if prev_mtime_ns is not None:
            try:
                cur_stat = conf_path.stat()
                if cur_stat.st_mtime_ns <= prev_mtime_ns:
                    os.utime(
                        conf_path,
                        ns=(cur_stat.st_atime_ns, prev_mtime_ns + 1000),
                    )
            except OSError:
                pass
