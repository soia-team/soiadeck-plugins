from __future__ import annotations

import hashlib
import logging
import os
import time

from ..adapters import safe_paths
from ..errors import ApiError
from ..messages import Message
from ..read_models.install_task import task_public
from ..redaction import redact_line
from .operations import OperationFailed, OperationHandedOver, OperationInterrupted, Task

_LOG = logging.getLogger("local_llm.market.install")

MARKET_TMP = ".soiadeck-download"
MARKET_SPACE_FACTOR = 1.1
MARKET_RETRY = 2
MARKET_MIN_SPEED = 1 << 16
SHA256_CHUNK = 1 << 20

DOWNLOAD_FAILED_CODE = "provider.market.download_failed"
DOWNLOAD_VERIFY_FAILED_CODE = "provider.market.download_verify_failed"

_HEX_CHARS = frozenset("0123456789abcdefABCDEF")


class _MarketInstallError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _normalize_sha256(value):
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if raw.lower().startswith("sha256:"):
        raw = raw[7:].strip()
    if len(raw) == 64 and all(ch in _HEX_CHARS for ch in raw):
        return raw.lower()
    return None


def _extract_sha256(file_meta):
    if not isinstance(file_meta, dict):
        return None
    for key in ("sha256", "Sha256"):
        sha = _normalize_sha256(file_meta.get(key))
        if sha:
            return sha
    lfs = file_meta.get("lfs")
    if isinstance(lfs, dict):
        return _normalize_sha256(lfs.get("oid"))
    return None


def _sha256_file(path, task):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            task["_handle"].raise_if_stopping()
            chunk = fh.read(SHA256_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _find_aria2_controls(tmp):
    controls = []
    for root, _dirs, names in os.walk(tmp):
        for name in names:
            if name.endswith(".aria2"):
                controls.append(os.path.relpath(os.path.join(root, name), tmp))
    controls.sort()
    return controls


class MarketInstallService:
    """Downloads one repository beside its target and moves it into place when complete."""

    def __init__(
        self, *, dirs, tasks, downloader, machine, detail, cache, models, hardware, has_aria2c, gguf, market_http, rescan_sync
    ):
        self._dirs = dirs
        self._tasks = tasks
        self._downloader = downloader
        self._machine = machine
        self._detail = detail
        self._cache = cache
        self._models = models
        self._hw = hardware
        self._has_aria2c = has_aria2c
        self._gguf = gguf
        self._http = market_http
        self._rescan_sync = rescan_sync

    def sample(self, t):
        if t["state"] not in ("downloading", "verifying"):
            return
        done = self._dirs.dir_bytes(t["_tmp"])
        now = time.time()
        prev_b, prev_t = t["_last"]
        dt = now - prev_t
        if dt >= 1.0:
            sp = int((done - prev_b) / dt) if done > prev_b else None
            t["speed_bps"] = sp
            left = (t["bytes_total"] or 0) - done
            t["eta_seconds"] = (
                int(left / sp) if sp and sp >= MARKET_MIN_SPEED and left > 0 else None
            )
            t["_last"] = (done, now)
        t["bytes_done"] = done

    def tasks(self):
        tasks = self._tasks.snapshot()
        for t in tasks:
            self.sample(t)
        tasks.sort(key=lambda t: t["started_at"], reverse=True)
        return 200, {"tasks": [task_public(t) for t in tasks]}

    def _already_valid(self, dest, f, task):
        if not os.path.isfile(dest) or os.path.exists(f"{dest}.aria2"):
            return False
        if f["size"] is None or os.path.getsize(dest) != f["size"]:
            return False
        expected = f.get("sha256")
        if not expected:
            return True
        actual = _sha256_file(dest, task)
        if actual == expected:
            return True
        self._drop(task, f["rel"])
        return False

    @staticmethod
    def _drop(task, rel):
        """Remove one damaged download, only inside this task's own directory."""
        for name in (rel, f"{rel}.aria2"):
            safe_paths.remove_file(task["dir"], *task["_parts"], name)

    def _verify_files(self, tmp, task):
        controls = _find_aria2_controls(tmp)
        if controls:
            raise _MarketInstallError(
                DOWNLOAD_FAILED_CODE,
                f"incomplete download control file remained: {controls[0]}",
            )
        total_bytes = 0
        for f in task["_files"]:
            task["_handle"].raise_if_stopping()
            rel = f["rel"]
            dest = safe_paths.checked_path(task["dir"], *task["_parts"], rel)
            if not os.path.isfile(dest):
                raise _MarketInstallError(
                    DOWNLOAD_VERIFY_FAILED_CODE,
                    f"{rel} missing after download",
                )
            got = os.path.getsize(dest)
            if f["size"] is not None and got != f["size"]:
                self._drop(task, rel)
                raise _MarketInstallError(
                    DOWNLOAD_VERIFY_FAILED_CODE,
                    f"{rel} size mismatch: got {got}, expected {f['size']}",
                )
            expected = f.get("sha256")
            if expected:
                actual = _sha256_file(dest, task)
                if actual != expected:
                    _LOG.warning(
                        "model_download_verify_failed file=%s expected=%s actual=%s",
                        rel,
                        expected,
                        actual,
                    )
                    self._drop(task, rel)
                    raise _MarketInstallError(
                        DOWNLOAD_VERIFY_FAILED_CODE,
                        f"{rel} sha256 mismatch",
                    )
            total_bytes += got
        return total_bytes

    def check(self, req) -> tuple[str, str]:
        """Refuse what can be known at once; return the model directory and the new folder's name."""
        code = req.reject_reason()
        if code is not None:
            raise ApiError("request.invalid_body", str(Message(code)), reason=code)
        allowed = self._dirs.dirs()
        if not allowed:
            raise _refused("provider.market.no_model_directories")
        root = self._dirs.dir_ok(req.base)
        if root is None:
            raise ApiError(
                "request.invalid_body",
                "Choose one of the configured model directories",
                field="dir",
                reason="provider.market.install_directory_not_allowed",
                allowed=allowed,
            )
        name = self._dirs.repo_name(req.rid)
        if os.path.lexists(os.path.join(root, name)):
            raise _refused("provider.market.target_exists", name=name)
        return root, name

    def run(self, request, handle: Task) -> dict:
        """Download, verify and publish; raises when it fails or has to stop."""
        root, name = self.check(request)
        task = self._plan(request, root, name, handle)
        handle.progress = lambda: self._progress(task)
        with self._tasks.lock:
            self._tasks.add(task)
        try:
            self._download(task)
            task["state"] = "verifying"
            task["bytes_done"] = self._publish(task)
            task["state"] = "done"
        except (OperationInterrupted, OperationHandedOver):
            task["state"] = "cancelled"
            raise
        except _MarketInstallError as exc:
            raise self._failed(task, exc.code, exc.detail) from exc
        except OSError as exc:
            raise self._failed(task, DOWNLOAD_FAILED_CODE, str(self._http.describe_failure(exc))) from exc
        finally:
            task["finished_at"] = int(time.time())
            task["speed_bps"] = task["eta_seconds"] = None
        self._after_change()
        _LOG.info("model downloaded: files=%d bytes=%d", len(task["_files"]), task["bytes_done"])
        return task_public(task)

    @staticmethod
    def _failed(task, code: str, detail: str) -> OperationFailed:
        task["state"] = "failed"
        task["error_code"], task["error"] = code, redact_line(detail)
        return OperationFailed(code, result=task_public(task), detail=redact_line(detail))

    def _plan(self, request, root: str, name: str, handle: Task) -> dict:
        detail = self._detail(request.rid, request.source)
        handle.raise_if_stopping()
        if detail.get("error"):
            raise OperationFailed("provider.market.file_list_failed", cause=detail.get("error_code"))
        files = [
            {"name": item["name"], "rel": rel, "size": item.get("size"), "sha256": _extract_sha256(item)}
            for item in detail.get("files") or []
            if (rel := self._dirs.safe_rel(item.get("name")))
        ]
        if not files:
            raise OperationFailed("provider.market.empty_repository")
        total = sum(item["size"] or 0 for item in files) or None
        free = self._machine.free_bytes(root)
        if total and free is not None and free < total * MARKET_SPACE_FACTOR:
            raise OperationFailed(
                "provider.market.insufficient_space",
                needed=self._hw.human_size(int(total * MARKET_SPACE_FACTOR)),
                free=self._hw.human_size(free),
            )
        parts = (MARKET_TMP, self._dirs.safe_seg(request.rid))
        try:
            staged = safe_paths.make_directories(root, *parts)
        except OSError as exc:
            raise OperationFailed(DOWNLOAD_FAILED_CODE, detail=f"{type(exc).__name__}: {exc}") from exc
        return {
            "task_id": handle.id,
            "id": request.rid,
            "source": request.source,
            "dir": root,
            "target": os.path.join(root, name),
            "state": "downloading",
            "downloader": "aria2c" if self._has_aria2c() else "urllib",
            "files_total": len(files),
            "files_done": 0,
            "bytes_total": total,
            "bytes_done": self._dirs.dir_bytes(staged),
            "speed_bps": None,
            "eta_seconds": None,
            "error": None,
            "error_code": None,
            "started_at": int(time.time()),
            "finished_at": None,
            "_files": files,
            "_tmp": staged,
            "_parts": parts,
            "_name": name,
            "_handle": handle,
            "_last": (0, time.time()),
        }

    def _progress(self, task) -> dict:
        self.sample(task)
        total, done = task["bytes_total"], task["bytes_done"]
        return {
            "percent": min(100, round(done / total * 100)) if total else None,
            "bytes_done": done,
            "bytes_total": total,
            "files_done": task["files_done"],
            "files_total": task["files_total"],
            "speed_bps": task["speed_bps"],
            "eta_seconds": task["eta_seconds"],
        }

    def _download(self, task) -> None:
        for item in task["_files"]:
            task["_handle"].raise_if_stopping()
            rel = item["rel"]
            folder, _, _file = rel.rpartition("/")
            if folder:
                safe_paths.make_directories(task["dir"], *task["_parts"], folder)
            # Checked again for every file: the directory is the user's and may change meanwhile.
            dest = safe_paths.checked_path(task["dir"], *task["_parts"], rel)
            if not self._already_valid(dest, item, task):
                self._fetch(task, item, dest)
            task["files_done"] += 1

    def _fetch(self, task, item, dest: str) -> None:
        url = self._gguf.file_url(task["id"], task["source"], item["name"])
        stopping = task["_handle"].stopping
        for attempt in range(MARKET_RETRY + 1):
            try:
                if task["downloader"] == "aria2c":
                    finished = self._downloader.aria2c(url, task["_tmp"], item["rel"], stopping)
                else:
                    finished = self._downloader.urllib_get(url, dest, stopping, item["size"])
            except Exception as exc:  # noqa: BLE001 any failure of one attempt is retried
                task["_handle"].raise_if_stopping()
                if attempt == MARKET_RETRY:
                    raise _MarketInstallError(
                        DOWNLOAD_FAILED_CODE, f"{item['rel']}: {self._http.describe_failure(exc)}"
                    ) from exc
                stopping.wait(1.5 * (attempt + 1))
                continue
            if not finished:
                task["_handle"].raise_if_stopping()
            return

    def _publish(self, task) -> int:
        total = self._verify_files(task["_tmp"], task)
        task["_handle"].raise_if_stopping()
        staged = safe_paths.checked_path(task["dir"], *task["_parts"])
        target = safe_paths.checked_path(task["dir"], task["_name"])
        if os.path.lexists(target):
            raise _MarketInstallError("provider.market.target_exists", f"{task['_name']} appeared during the download")
        os.rename(staged, target)
        return total or task["bytes_total"] or 0

    def _after_change(self) -> None:
        self._cache.clear()
        try:
            if self._rescan_sync() is None:
                self._models.rescan()
        except Exception as exc:  # noqa: BLE001 the files are in place either way
            _LOG.warning("rescan after download failed: %s", type(exc).__name__)

    def cancel(self, task_id: str, operations) -> dict:
        """Ask a download to stop; what is on disk stays so it can continue later."""
        task = next((row for row in self._tasks.snapshot() if row["task_id"] == task_id), None)
        if operations.cancel(task_id):
            return {"task_id": task_id, "state": "cancelling"}
        if task is None and operations.get(task_id) is None:
            raise ApiError("resource.not_found", "No such download", resource="operation")
        raise ApiError("conflict.target_finalized", "This download has already ended")


def _refused(code: str, **args) -> ApiError:
    return ApiError("conflict.capability_unavailable", str(Message(code, **args)), reason=code, **args)
