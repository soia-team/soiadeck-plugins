"""Find an inference program, start it detached with its own log, and wait until it answers."""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from ..adapters.process_ledger import ROLE_MODEL, OwnedProcess, ProcessLedger, alive
from ..adapters.safe_paths import make_directories
from ..redaction import redact, redact_line
from ..runtime_context import current

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_LOG = logging.getLogger("local_llm.launch")
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
READY_TIMEOUT_S = 180.0
_LOG_TAIL_BYTES = 8192
MODEL_LOG_MAX_BYTES = 50 * 1024 * 1024
MODEL_LOG_RETENTION_DAYS = 14
_MONTH_DIR_RE = re.compile(r"\d{4}-\d{2}\Z")
_MAX_PROBE_BYTES = 65536
_POLL_SLICE_S = 0.25
_RETRY_DELAY_S = 0.5
_MAX_CONSECUTIVE_DISCONNECTS = 3
_PROBE_HEADER = "X-Readiness-Probe"
_DISCONNECT_EXC = (
    http.client.HTTPException,
    ConnectionResetError,
    ConnectionAbortedError,
    BrokenPipeError,
)
_FATAL_ERROR_RE = re.compile(
    r"(?i)(?:valueerror|model type .* not supported|not supported|unsupported"
    r"|importerror|modulenotfounderror|keyerror|runtimeerror|out of memory"
    r"|cuda error|metal.*error|invalid model|failed to load|cannot load)"
)


class ProgramNotFoundError(RuntimeError):
    def __init__(self, program: str, searched: list[str]):
        super().__init__(program)
        self.program, self.searched = program, searched


def _venv_bin() -> str | None:
    folder = os.path.join(current().mlx_venv, "bin")
    return folder if os.path.isdir(folder) else None


def find_program(name: str) -> str:
    """Look in the Python environment first, then in PATH; never guess another environment."""
    if os.sep in name:
        if os.path.isfile(name) and os.access(name, os.X_OK):
            return name
        raise ProgramNotFoundError(name, [os.path.dirname(name)])
    venv = _venv_bin()
    path = current().child_env().get("PATH", os.defpath)
    for folder in ([venv] if venv else []) + [path]:
        found = shutil.which(name, path=folder)
        if found:
            return os.path.abspath(found)
    raise ProgramNotFoundError(name, [venv or os.path.join(current().mlx_venv, "bin"), "PATH"])


def engine_settings(config: str) -> Path:
    """A private directory where omlx keeps settings, logs and cache for one configuration.

    omlx writes the port and directory it was started with into its settings, so without
    this it would change what the user's own omlx starts with.
    """
    root = current().data_dir
    name = f"{re.sub(r'[^A-Za-z0-9._-]', '_', config)[:60]}-{hashlib.sha256(config.encode()).hexdigest()[:8]}"
    path = Path(make_directories(str(root), "omlx", f"c-{name}"))
    for folder in (path.parent, path):
        folder.chmod(0o700)
    return path


def _user_packages(program: str) -> str | None:
    """Where ``pip install --user`` put this program's packages.

    Python looks for them below HOME, so a program with another HOME would not find its own code.
    """
    base = os.path.dirname(os.path.dirname(os.path.realpath(program)))
    home = os.path.realpath(current().user_home)
    return base if base.startswith(home + os.sep) else None


def launch_environment(
    extra: dict[str, str], *, program: str = "", settings: Path | None = None
) -> dict[str, str]:
    env = current().child_env()
    venv = _venv_bin()
    if venv:
        env["VIRTUAL_ENV"] = os.path.dirname(venv)
        env["PATH"] = f"{venv}{os.pathsep}{env.get('PATH', os.defpath)}"
    env.update(extra)
    if settings is not None:
        # The option on the command line decides, but parts of omlx only look here.
        env["OMLX_BASE_PATH"] = str(settings)
        # A script for other computers goes below the home directory whatever the options say.
        env["HOME"] = str(settings)
        packages = _user_packages(program)
        if packages:
            env.setdefault("PYTHONUSERBASE", packages)
        # Otherwise omlx also offers every model of the user's hub cache, none of which was checked.
        env["OMLX_HF_CACHE_ENABLED"] = "0"
    return env


def _model_logs_base() -> Path:
    root = current().model_logs_dir
    return Path(root) if root else current().data_dir / "model-logs"


def log_file_for(entry: dict) -> Path:
    base = _model_logs_base()
    folder = base / (os.path.basename(str(entry["path"]).rstrip("/")) or "model")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"serve_{entry['config']}.log"


def _truncate_to_tail(path: Path, max_bytes: int) -> bool:
    """Keep only the trailing ``max_bytes`` of an oversized log file."""
    if max_bytes <= 0:
        return False
    try:
        size = path.stat().st_size
        if size <= max_bytes:
            return False
        with open(path, "rb") as handle:
            handle.seek(size - max_bytes)
            tail = handle.read(max_bytes)
        tmp = path.with_name(f".{path.name}.trim")
        with open(tmp, "wb") as out:
            out.write(tail)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _archive(log: Path, *, max_bytes: int = MODEL_LOG_MAX_BYTES) -> Path | None:
    """Move an earlier log into its month, capping size and without replacing existing files."""
    try:
        if log.is_symlink() or not log.is_file():
            return None
        st = log.stat()
        if st.st_size == 0:
            return None
        day = date.fromtimestamp(st.st_mtime)
        folder = log.parent / f"{day:%Y-%m}"
        folder.mkdir(exist_ok=True)
        for number in range(1, 1000):
            suffix = "" if number == 1 else f".{number}"
            dest = folder / f"{log.stem}.{day.isoformat()}{suffix}.log"
            try:
                os.link(log, dest)
            except FileExistsError:
                continue
            log.unlink()
            if max_bytes > 0 and st.st_size > max_bytes:
                _truncate_to_tail(dest, max_bytes)
            return dest
    except OSError as exc:
        _LOG.warning("log could not be archived: %s", type(exc).__name__)
    return None


def rotate_and_prune_model_logs(
    base_dir: Path | None = None,
    *,
    max_file_bytes: int = MODEL_LOG_MAX_BYTES,
    retention_days: int = MODEL_LOG_RETENTION_DAYS,
    now: float | None = None,
) -> dict[str, int]:
    """Rotate oversized model logs and delete archived logs past the retention window."""
    base = _model_logs_base() if base_dir is None else Path(base_dir)
    if not base.exists() or base.is_symlink() or not base.is_dir():
        return {"rotated_files": 0, "pruned_files": 0, "reclaimed_bytes": 0}
    now_ts = time.time() if now is None else float(now)
    cutoff_ts = now_ts - max(0, int(retention_days)) * 86400
    rotated = 0
    pruned = 0
    reclaimed = 0

    try:
        model_dirs = list(base.iterdir())
    except OSError:
        return {"rotated_files": 0, "pruned_files": 0, "reclaimed_bytes": 0}

    for model_dir in model_dirs:
        if model_dir.is_symlink() or not model_dir.is_dir():
            continue
        try:
            children = list(model_dir.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_symlink():
                continue
            if child.is_file() and child.suffix == ".log":
                try:
                    size = child.stat().st_size
                except OSError:
                    continue
                if max_file_bytes > 0 and size >= max_file_bytes:
                    if _archive(child, max_bytes=max_file_bytes) is not None:
                        rotated += 1
            elif child.is_dir() and _MONTH_DIR_RE.match(child.name):
                try:
                    archived_files = list(child.iterdir())
                except OSError:
                    continue
                for archived in archived_files:
                    if archived.is_symlink() or not archived.is_file() or archived.suffix != ".log":
                        continue
                    try:
                        ast = archived.stat()
                    except OSError:
                        continue
                    if ast.st_mtime < cutoff_ts:
                        try:
                            archived.unlink(missing_ok=True)
                            pruned += 1
                            reclaimed += ast.st_size
                        except OSError:
                            continue
                    elif max_file_bytes > 0 and ast.st_size > max_file_bytes:
                        before = ast.st_size
                        if _truncate_to_tail(archived, max_file_bytes):
                            rotated += 1
                            reclaimed += max(0, before - max_file_bytes)
                try:
                    if not any(child.iterdir()):
                        child.rmdir()
                except OSError:
                    pass
    return {"rotated_files": rotated, "pruned_files": pruned, "reclaimed_bytes": reclaimed}


def log_tail(log: Path) -> str:
    try:
        with open(log, "rb") as handle:
            handle.seek(max(0, log.stat().st_size - _LOG_TAIL_BYTES))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return redact("\n".join(text.splitlines()[-20:]))


def _fatal_log_line(tail: str) -> str:
    for line in reversed(tail.splitlines()):
        cleaned = line.strip()
        if cleaned and _FATAL_ERROR_RE.search(cleaned):
            return redact_line(cleaned, limit=300)
    return ""


def _last_log_line(tail: str) -> str:
    for line in reversed(tail.splitlines()):
        cleaned = line.strip()
        if cleaned:
            return redact_line(cleaned, limit=300)
    return ""


def start(ledger: ProcessLedger, entry: dict, argv: list[str], env: dict[str, str]) -> tuple[OwnedProcess, Path]:
    """Start one model in its own session so it outlives this process."""
    log = log_file_for(entry)
    _archive(log)
    rotate_and_prune_model_logs()
    record = ledger.begin(entry["config"], ROLE_MODEL, int(entry["port"]), argv)
    try:
        with open(log, "ab") as output:
            process = subprocess.Popen(
                argv, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=output, start_new_session=True
            )
    except OSError:
        ledger.discard(record)
        raise
    # Collect the exit status, or a stopped model would stay behind as a zombie.
    threading.Thread(target=process.wait, name=f"local-llm-model-{process.pid}", daemon=True).start()
    owned = ledger.complete(record, process.pid)
    _LOG.info("model started: config=%s pid=%d port=%s", entry["config"], process.pid, entry["port"])
    return owned, log


def _extract_error_detail(raw: bytes, status: int) -> str:
    text = raw.decode("utf-8", "replace").strip()
    detail = ""
    if text:
        try:
            doc = json.loads(text)
        except ValueError:
            detail = text
        else:
            if isinstance(doc, dict):
                err = doc.get("error")
                if isinstance(err, dict):
                    detail = str(err.get("message") or err.get("type") or err)
                elif isinstance(err, str):
                    detail = err
                elif doc.get("message"):
                    detail = str(doc["message"])
                else:
                    detail = text
            else:
                detail = text
    return redact_line(detail, limit=300) if detail else f"HTTP {status}"


def _pick_served_model(raw: bytes, preferred: str | None) -> str | None:
    try:
        doc = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return preferred
    items = doc.get("data") if isinstance(doc, dict) else None
    if not isinstance(items, list):
        return preferred
    ids = [str(row["id"]) for row in items if isinstance(row, dict) and row.get("id")]
    if not ids:
        return preferred
    if preferred:
        if preferred in ids:
            return preferred
        base = os.path.basename(preferred.rstrip("/"))
        for candidate in ids:
            if candidate == base or os.path.basename(candidate.rstrip("/")) == base:
                return candidate
    return ids[0]


def _run_in_thread(owned: OwnedProcess, abandoned: threading.Event, deadline: float, fn) -> tuple[str, object]:
    """Run one blocking HTTP call in a daemon thread so handover and exit wake promptly."""
    box: list[tuple[str, object]] = []
    done = threading.Event()

    def worker() -> None:
        try:
            box.append(("done", fn()))
        except Exception as exc:  # noqa: BLE001 caller decides transient vs fatal
            box.append(("error", exc))
        finally:
            done.set()

    threading.Thread(target=worker, name=f"local-llm-probe-{owned.pid}", daemon=True).start()
    while not done.is_set():
        if abandoned.is_set():
            return "abandoned", None
        if not alive(owned.pid):
            return "exited", None
        if time.monotonic() > deadline:
            return "timeout", None
        abandoned.wait(_POLL_SLICE_S)
    return box[0] if box else ("error", RuntimeError("probe_empty"))


def _probe_models_list(port: int, timeout: float) -> tuple[str, object]:
    try:
        with _OPENER.open(f"http://127.0.0.1:{port}/v1/models", timeout=timeout) as reply:
            if 200 <= reply.status < 300:
                return "ok", reply.read(_MAX_PROBE_BYTES)
            if 300 <= reply.status < 400:
                return "failed", f"Unexpected redirect HTTP {reply.status}"
            return "retry", f"HTTP {reply.status}"
    except urllib.error.HTTPError as exc:
        try:
            if 300 <= exc.code < 400:
                return "failed", f"Unexpected redirect HTTP {exc.code}"
            raw = exc.read(_MAX_PROBE_BYTES) if exc.fp is not None else b""
        finally:
            exc.close()
        detail = _extract_error_detail(raw, exc.code)
        if exc.code in (429, 503) and not _FATAL_ERROR_RE.search(detail):
            return "retry", detail
        if 400 <= exc.code < 600:
            return "failed", detail
        return "retry", detail
    except (OSError, ValueError, urllib.error.URLError):
        return "retry", ""


def _probe_shared_status(port: int, timeout: float) -> tuple[str, str]:
    try:
        with _OPENER.open(f"http://127.0.0.1:{port}/v1/models/status", timeout=timeout) as reply:
            if 200 <= reply.status < 300:
                raw = reply.read(_MAX_PROBE_BYTES)
                try:
                    doc = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    return "failed", "Invalid /v1/models/status JSON response"
                if isinstance(doc, dict):
                    return "ready", ""
            if 300 <= reply.status < 400:
                return "failed", f"Unexpected redirect HTTP {reply.status}"
            return "retry", f"HTTP {reply.status}"
    except urllib.error.HTTPError as exc:
        try:
            if 300 <= exc.code < 400:
                return "failed", f"Unexpected redirect HTTP {exc.code}"
            if exc.code == 404:
                # Older shared servers do not expose /v1/models/status.
                return "ready", ""
            raw = exc.read(_MAX_PROBE_BYTES) if exc.fp is not None else b""
        finally:
            exc.close()
        detail = _extract_error_detail(raw, exc.code)
        if exc.code in (429, 503) and not _FATAL_ERROR_RE.search(detail):
            return "retry", detail
        return "failed", detail
    except (OSError, ValueError, urllib.error.URLError):
        return "retry", ""


def _probe_completion(port: int, model_id: str, timeout: float) -> tuple[str, str]:
    payload = json.dumps({
        "model": model_id,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 1,
        "temperature": 0,
        "stream": False,
    }).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            _PROBE_HEADER: "1",
        },
    )
    try:
        with _OPENER.open(request, timeout=timeout) as reply:
            raw = reply.read(_MAX_PROBE_BYTES)
            if 300 <= reply.status < 400:
                return "failed", f"Unexpected redirect HTTP {reply.status}"
            if not (200 <= reply.status < 300):
                detail = _extract_error_detail(raw, reply.status)
                if reply.status in (429, 503) and not _FATAL_ERROR_RE.search(detail):
                    return "retry", detail
                return "failed", detail
            try:
                doc = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                return "failed", "Invalid chat completion JSON response"
            choices = doc.get("choices") if isinstance(doc, dict) else None
            if isinstance(choices, list) and choices:
                return "ready", ""
            usage = doc.get("usage") if isinstance(doc, dict) else None
            if isinstance(usage, dict) and isinstance(usage.get("completion_tokens"), int):
                return "ready", ""
            if isinstance(doc, dict) and doc.get("error"):
                return "failed", _extract_error_detail(raw, reply.status)
            return "failed", "Model answered without choices"
    except urllib.error.HTTPError as exc:
        try:
            if 300 <= exc.code < 400:
                return "failed", f"Unexpected redirect HTTP {exc.code}"
            raw = exc.read(_MAX_PROBE_BYTES) if exc.fp is not None else b""
        finally:
            exc.close()
        detail = _extract_error_detail(raw, exc.code)
        if exc.code in (429, 503) and not _FATAL_ERROR_RE.search(detail):
            return "retry", detail
        return "failed", detail
    except _DISCONNECT_EXC as exc:
        return "disconnected", redact_line(f"{type(exc).__name__}: {exc}", limit=300)
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, _DISCONNECT_EXC):
            return "disconnected", redact_line(f"{type(exc.reason).__name__}: {exc.reason}", limit=300)
        return "retry", ""
    except (OSError, ValueError):
        return "retry", ""


def probe_ready(
    owned: OwnedProcess,
    abandoned: threading.Event,
    *,
    timeout_s: float = READY_TIMEOUT_S,
    model_id: str | None = None,
    shared: bool = False,
    log_path: Path | None = None,
) -> tuple[str, str]:
    """Return ``(outcome, detail)`` where outcome is ready/failed/exited/timeout/abandoned."""
    elapsed_s = max(0.0, time.time() - owned.recorded_at)
    deadline = time.monotonic() + max(0.0, float(timeout_s) - elapsed_s)
    listed_raw: bytes | None = None
    while listed_raw is None:
        if abandoned.is_set():
            return "abandoned", ""
        if not alive(owned.pid):
            return "exited", ""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "timeout", ""
        status, value = _run_in_thread(
            owned, abandoned, deadline, lambda t=max(0.5, min(2.0, remaining)): _probe_models_list(owned.port, t)
        )
        if status in ("abandoned", "exited", "timeout"):
            return status, ""
        if status == "done":
            kind, payload = value  # type: ignore[misc]
            if kind == "ok":
                listed_raw = payload
                break
            if kind == "failed":
                return "failed", str(payload)
        if time.monotonic() > deadline:
            return "timeout", ""
        abandoned.wait(_RETRY_DELAY_S)

    target_model = _pick_served_model(listed_raw, model_id)
    consecutive_disconnects = 0
    while True:
        if abandoned.is_set():
            return "abandoned", ""
        if not alive(owned.pid):
            return "exited", ""
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return "timeout", ""
        if shared:
            call = lambda t=max(1.0, min(5.0, remaining)): _probe_shared_status(owned.port, t)  # noqa: E731
        else:
            chosen = target_model or model_id or owned.name
            # Allow lazy weight loading to consume the remaining startup budget.
            call = lambda t=max(1.0, remaining), m=chosen: _probe_completion(owned.port, m, t)  # noqa: E731
        status, value = _run_in_thread(owned, abandoned, deadline, call)
        if status in ("abandoned", "exited", "timeout"):
            return status, ""
        if status == "done":
            kind, detail = value  # type: ignore[misc]
            if kind == "ready":
                return "ready", ""
            if kind == "failed":
                return "failed", detail
            if kind == "disconnected":
                consecutive_disconnects += 1
                tail = log_tail(log_path) if log_path is not None else ""
                fatal = _fatal_log_line(tail)
                if fatal:
                    return "failed", fatal
                if consecutive_disconnects >= _MAX_CONSECUTIVE_DISCONNECTS:
                    last_line = _last_log_line(tail)
                    return "failed", last_line or detail or "Connection dropped during readiness probe"
            else:
                consecutive_disconnects = 0
        if time.monotonic() > deadline:
            return "timeout", ""
        abandoned.wait(_RETRY_DELAY_S)


def wait_until_ready(
    owned: OwnedProcess,
    abandoned: threading.Event,
    *,
    timeout_s: float = READY_TIMEOUT_S,
    model_id: str | None = None,
    shared: bool = False,
    log_path: Path | None = None,
) -> str:
    """Return ``ready``, ``failed``, ``exited``, ``timeout`` or ``abandoned``."""
    outcome, _detail = probe_ready(
        owned,
        abandoned,
        timeout_s=timeout_s,
        model_id=model_id,
        shared=shared,
        log_path=log_path,
    )
    return outcome
