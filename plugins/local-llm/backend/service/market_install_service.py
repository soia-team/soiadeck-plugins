from __future__ import annotations

import hashlib
import logging
import os
import threading
import time

from ..messages import say
from ..read_models.install_task import task_public
from ..redaction import redact_line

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
            if task["cancel"]:
                return None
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


def _remove_corrupted_file(dest):
    for path in (dest, f"{dest}.aria2"):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


class MarketInstallService:
    def __init__(
        self,
        *,
        dirs,
        tasks,
        downloader,
        machine,
        detail,
        cache,
        models,
        host_actions,
        hardware,
        has_aria2c,
        gguf,
        market_http,
        rescan_sync=None,
    ):
        self._dirs = dirs
        self._tasks = tasks
        self._downloader = downloader
        self._machine = machine
        self._detail = detail
        self._cache = cache
        self._models = models
        self._host_actions = host_actions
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
        if actual is None:
            return False
        if actual == expected:
            return True
        _remove_corrupted_file(dest)
        return False

    def _verify_files(self, tmp, task):
        controls = _find_aria2_controls(tmp)
        if controls:
            raise _MarketInstallError(
                DOWNLOAD_FAILED_CODE,
                f"incomplete download control file remained: {controls[0]}",
            )
        verified_count = 0
        total_bytes = 0
        for f in task["_files"]:
            if task["cancel"]:
                return None
            rel = f["rel"]
            dest = os.path.join(tmp, rel)
            if not os.path.isfile(dest):
                raise _MarketInstallError(
                    DOWNLOAD_VERIFY_FAILED_CODE,
                    f"{rel} missing after download",
                )
            got = os.path.getsize(dest)
            if f["size"] is not None and got != f["size"]:
                _remove_corrupted_file(dest)
                raise _MarketInstallError(
                    DOWNLOAD_VERIFY_FAILED_CODE,
                    f"{rel} size mismatch: got {got}, expected {f['size']}",
                )
            expected = f.get("sha256")
            if expected:
                actual = _sha256_file(dest, task)
                if actual is None:
                    return None
                if actual != expected:
                    _LOG.warning(
                        "model_download_verify_failed file=%s expected=%s actual=%s",
                        rel,
                        expected,
                        actual,
                    )
                    _remove_corrupted_file(dest)
                    raise _MarketInstallError(
                        DOWNLOAD_VERIFY_FAILED_CODE,
                        f"{rel} sha256 mismatch",
                    )
                verified_count += 1
            total_bytes += got
        return total_bytes, verified_count

    def worker(self, task):
        tmp, target = task["_tmp"], task["target"]
        try:
            os.makedirs(tmp, exist_ok=True)
            for f in task["_files"]:
                if task["cancel"]:
                    task["state"] = "cancelled"
                    return
                rel = f["rel"]
                dest = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                if self._already_valid(dest, f, task):
                    if task["cancel"]:
                        task["state"] = "cancelled"
                        return
                    task["files_done"] += 1
                    continue
                url = self._gguf.file_url(task["id"], task["source"], f["name"])
                last = None
                for attempt in range(MARKET_RETRY + 1):
                    try:
                        if task["downloader"] == "aria2c":
                            ok = self._downloader.aria2c(url, tmp, rel, task, f["size"])
                        else:
                            ok = self._downloader.urllib_get(url, dest, task, f["size"])
                        if not ok:
                            task["state"] = "cancelled"
                            return
                        last = None
                        break
                    except Exception as e:  # noqa: BLE001
                        last = e
                        if attempt < MARKET_RETRY and not task["cancel"]:
                            time.sleep(1.5 * (attempt + 1))
                if last is not None:
                    raise _MarketInstallError(
                        DOWNLOAD_FAILED_CODE,
                        f"{rel}: {self._http.describe_failure(last)}",
                    )
                task["files_done"] += 1

            task["state"] = "verifying"
            result = self._verify_files(tmp, task)
            if result is None:
                task["state"] = "cancelled"
                return
            total_bytes, verified_count = result

            if os.path.exists(target):
                raise _MarketInstallError(
                    DOWNLOAD_FAILED_CODE,
                    f"target directory appeared during download: {target}",
                )
            os.rename(tmp, target)

            self._cache.clear()
            try:
                rescan_ok = (
                    self._rescan_sync() if self._rescan_sync is not None else None
                )
                if rescan_ok is None:
                    self._models.rescan()
            except Exception as exc:  # noqa: BLE001 - keep atomic install even if rescan fails
                _LOG.warning(
                    "post_install_rescan_failed error=%s",
                    type(exc).__name__,
                )

            task["bytes_done"] = total_bytes or task["bytes_total"]
            task["state"] = "done"
            _LOG.info(
                "model_download_done files=%d bytes=%d verified=%d",
                len(task["_files"]),
                total_bytes,
                verified_count,
            )
        except _MarketInstallError as e:
            task["state"] = "failed"
            task["error_code"] = e.code
            task["error"] = redact_line(e.detail)
        except Exception as e:  # noqa: BLE001
            task["state"] = "failed"
            task["error_code"] = DOWNLOAD_FAILED_CODE
            task["error"] = str(self._http.describe_failure(e))
        finally:
            task["finished_at"] = int(time.time())
            task["speed_bps"] = None
            task["eta_seconds"] = None
            if task["state"] == "done":
                self._host_actions.settle_completed(task["task_id"])
            elif task["state"] == "cancelled":
                self._host_actions.settle_cancelled(task["task_id"])
            else:
                self._host_actions.settle_rejected(task["task_id"])

    def install(self, req):
        reason = req.reject_reason()
        if reason:
            return 400, say("error", reason)

        dirs = self._dirs.dirs()
        if not dirs:
            return 400, say("error", "provider.market.no_model_directories")
        real = self._dirs.dir_ok(req.base) if req.base else dirs[0]
        if not real:
            return 400, {
                **say("error", "provider.market.install_directory_not_allowed"),
                "allowed": dirs,
            }

        target = os.path.join(real, self._dirs.repo_name(req.rid))
        if os.path.exists(target):
            return 400, say("error", "provider.market.target_exists", name=os.path.basename(target))

        det = self._detail(req.rid, req.source)
        if det.get("error"):
            return 400, {**say("error", "provider.market.file_list_failed"), "cause": det["error_code"]}
        files = []
        for f in det.get("files") or []:
            rel = self._dirs.safe_rel(f.get("name"))
            if rel:
                files.append(
                    {
                        "name": f["name"],
                        "rel": rel,
                        "size": f.get("size"),
                        "sha256": _extract_sha256(f),
                    }
                )
        if not files:
            return 400, say("error", "provider.market.empty_repository")
        total = sum(f["size"] or 0 for f in files) or None

        free = self._machine.free_bytes(real)
        if total and free is not None and free < total * MARKET_SPACE_FACTOR:
            return 400, say(
                "error",
                "provider.market.insufficient_space",
                needed=self._hw.human_size(int(total * MARKET_SPACE_FACTOR)),
                free=self._hw.human_size(free),
            )

        with self._tasks.lock:
            for t in self._tasks.values():
                if t["id"] == req.rid and t["state"] in ("downloading", "verifying"):
                    return 400, {
                        **say("error", "provider.market.download_in_progress"),
                        "task_id": t["task_id"],
                    }
            tid = req.operation_id if req.operation_id else self._tasks.next_id()

        tmp = os.path.join(real, MARKET_TMP, self._dirs.safe_seg(req.rid))
        task = {
            "task_id": tid,
            "id": req.rid,
            "source": req.source,
            "dir": real,
            "target": target,
            "state": "downloading",
            "downloader": "aria2c" if self._has_aria2c() else "urllib",
            "files_total": len(files),
            "files_done": 0,
            "bytes_total": total,
            "bytes_done": self._dirs.dir_bytes(tmp) if os.path.isdir(tmp) else 0,
            "speed_bps": None,
            "eta_seconds": None,
            "error": None,
            "error_code": None,
            "started_at": int(time.time()),
            "finished_at": None,
            "_files": files,
            "_tmp": tmp,
            "cancel": False,
            "_last": (0, time.time()),
        }
        with self._tasks.lock:
            self._tasks.add(task)
        threading.Thread(
            target=self.worker,
            args=(task,),
            name="soiadeck-llm-market-install",
            daemon=True,
        ).start()
        return 200, task_public(task)
