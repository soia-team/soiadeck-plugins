"""Find an inference program, start it detached with its own log, and wait until it answers."""

from __future__ import annotations

import hashlib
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
from ..redaction import redact
from ..runtime_context import current

_LOG = logging.getLogger("local_llm.launch")
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
READY_TIMEOUT_S = 180.0
_LOG_TAIL_BYTES = 8192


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


def log_file_for(entry: dict) -> Path:
    root = current().model_logs_dir
    base = Path(root) if root else current().data_dir / "model-logs"
    folder = base / (os.path.basename(str(entry["path"]).rstrip("/")) or "model")
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"serve_{entry['config']}.log"


def _archive(log: Path) -> None:
    """Move an earlier log into its month, without replacing one that is already there."""
    try:
        if log.stat().st_size == 0:
            return
        day = date.fromtimestamp(log.stat().st_mtime)
        folder = log.parent / f"{day:%Y-%m}"
        folder.mkdir(exist_ok=True)
        for number in range(1, 1000):
            suffix = "" if number == 1 else f".{number}"
            try:
                os.link(log, folder / f"{log.stem}.{day.isoformat()}{suffix}.log")
            except FileExistsError:
                continue
            log.unlink()
            return
    except OSError as exc:
        _LOG.warning("log could not be archived: %s", type(exc).__name__)


def log_tail(log: Path) -> str:
    try:
        with open(log, "rb") as handle:
            handle.seek(max(0, log.stat().st_size - _LOG_TAIL_BYTES))
            text = handle.read().decode("utf-8", "replace")
    except OSError:
        return ""
    return redact("\n".join(text.splitlines()[-20:]))


def start(ledger: ProcessLedger, entry: dict, argv: list[str], env: dict[str, str]) -> tuple[OwnedProcess, Path]:
    """Start one model in its own session so it outlives this process."""
    log = log_file_for(entry)
    _archive(log)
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


def wait_until_ready(owned: OwnedProcess, abandoned: threading.Event, *, timeout_s: float = READY_TIMEOUT_S) -> str:
    """Return ``ready``, ``exited``, ``timeout`` or ``abandoned``."""
    deadline = owned.recorded_at + timeout_s
    while True:
        if abandoned.is_set():
            return "abandoned"
        if not alive(owned.pid):
            return "exited"
        try:
            with _OPENER.open(f"http://127.0.0.1:{owned.port}/v1/models", timeout=2) as reply:
                if 200 <= reply.status < 300:
                    return "ready"
        except (OSError, ValueError, urllib.error.URLError):
            pass
        if time.time() > deadline:
            return "timeout"
        abandoned.wait(0.5)
