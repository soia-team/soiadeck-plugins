"""Start the real plugin process against a temporary home, with stand-in system commands."""

from __future__ import annotations

import atexit
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import uuid

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
TOKEN = "proxy-credential-for-tests"
CONTROL_TOKEN = "control-credential-for-tests"
PREFIX = "/api/plugins/local-llm"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


_PROTECTED_PORTS = frozenset({5173, 9333, 21005, 21010, 21011, 21997, 21998, 21999})
_RESERVED_LOCK = threading.Lock()
_RESERVED_PORTS: set[int] = set()
_RESERVED_BASES: list[int] = []
_LEASE_DIR = Path(tempfile.gettempdir()) / "soiadeck-local-llm-test-ports"
_LEASE_LOCK = _LEASE_DIR / ".lock"


def _lease_file(pid: int) -> Path:
    return _LEASE_DIR / f"pid-{pid}.json"


def _pid_exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _clear_process_lease() -> None:
    try:
        _lease_file(os.getpid()).unlink(missing_ok=True)
    except OSError:
        pass


atexit.register(_clear_process_lease)


def _read_other_leases(my_pid: int) -> set[int]:
    taken: set[int] = set()
    for path in _LEASE_DIR.glob("pid-*.json"):
        stem = path.stem
        try:
            pid = int(stem.split("-", 1)[1])
        except (IndexError, ValueError):
            continue
        if pid == my_pid:
            continue
        if not _pid_exists(pid):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        try:
            bases = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(bases, list):
            for base in bases:
                if type(base) is int:
                    taken.update(range(base, base + 4))
    return taken


def free_port() -> int:
    """Ask the kernel for a free 4-port block leased exclusively across concurrent test processes."""
    _LEASE_DIR.mkdir(parents=True, exist_ok=True)
    my_pid = os.getpid()
    while True:
        with _RESERVED_LOCK, open(_LEASE_LOCK, "a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            taken = _read_other_leases(my_pid) | _RESERVED_PORTS
            held: list[socket.socket] = []
            try:
                base = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                held.append(base)
                base.bind(("127.0.0.1", 0))
                port = int(base.getsockname()[1])
                block = range(port, port + 4)
                if port + 10 >= 65536 or any(p in _PROTECTED_PORTS or p in taken for p in block):
                    continue
                if any(p in _PROTECTED_PORTS for p in range(port + 4, port + 10)):
                    continue
                for offset in range(1, 4):
                    extra = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    held.append(extra)
                    extra.bind(("127.0.0.1", port + offset))
                _RESERVED_PORTS.update(block)
                _RESERVED_BASES.append(port)
                lease_path = _lease_file(my_pid)
                tmp_path = lease_path.with_name(f".{lease_path.name}.tmp")
                tmp_path.write_text(json.dumps(_RESERVED_BASES), encoding="utf-8")
                os.replace(tmp_path, lease_path)
                return port
            except OSError:
                continue
            finally:
                for sock in held:
                    sock.close()
                fcntl.flock(lock_file, fcntl.LOCK_UN)


def request(port: int, method: str, path: str, body: dict | None = None, *, token: str | None = TOKEN, key: str | None = None):
    headers = {"X-Request-Id": "req-1"}
    if key is not None:
        headers["Idempotency-Key"] = key
    if token is not None:
        headers["X-SoiaDeck-Proxy-Token"] = token
    data = json.dumps(body).encode() if body is not None else None
    call = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method, headers=headers)
    try:
        with _OPENER.open(call, timeout=60) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read())


class FakeServer:
    """A loopback server; *routes* maps a path without its query to a document or a handler."""

    def __init__(self, routes: dict[str, object]):
        self.seen: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def _answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size)
                outer.seen.append(self.path)
                document = routes.get(self.path.split("?")[0])
                if callable(document):
                    document = document(self, body)
                    if document is None:
                        return
                raw = json.dumps(document if document is not None else {"error": "none"}).encode()
                self.send_response(200 if document is not None else 404)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_PUT = _answer

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class FakeHost:
    """The host's side of the gateway: admits everything unless a test says otherwise."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.refusals: dict[str, tuple[int, dict]] = {}
        self.tokens: set[str] = set()
        actions = ("inspect", "admit", "settle", "journal", "audit", "audit-query")
        self._server = FakeServer({f"/control/{action}": self._handler(action) for action in actions})
        self.url = f"{self._server.url}/control/"
        self.close = self._server.close

    def _handler(self, action: str):
        answers = {
            "inspect": {"ok": True, "disposition": "new"},
            "admit": {"ok": True, "request_id": "host-request", "receipt": "receipt-1"},
            "audit-query": {"ok": True, "records": []},
            "audit": {"ok": True, "audit_seq": 1},
        }

        def handle(handler, body):
            self.tokens.add(handler.headers["Authorization"])
            self.calls.append((action, json.loads(body)))
            if action not in self.refusals:
                return answers.get(action, {"ok": True})
            status, document = self.refusals[action]
            raw = json.dumps(document).encode()
            handler.send_response(status)
            handler.send_header("Content-Length", str(len(raw)))
            handler.end_headers()
            handler.wfile.write(raw)
            return None

        return handle

    def of(self, action: str) -> list[dict]:
        return [body for name, body in list(self.calls) if name == action]


class Machine:
    """A temporary user home, plugin directories and the commands the plugin will find."""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="local-llm-test-")).resolve()
        self.home = self.root / "user home"
        self.models = self.home / "models"
        self.plugin = self.root / "plugins/local-llm"
        self.commands = self.root / "commands"
        for folder in (self.models, self.commands, *(self.plugin / n for n in ("data", "config", "runtime"))):
            folder.mkdir(parents=True)
        self.base_port = free_port()
        self.context = {
            "schema": "soiadeck.local-models-context/1",
            "user_home": str(self.home),
            "models_dirs": [str(self.models)],
            "models_dirs_source": "preference",
            "gateway_port": free_port(),
            "models_base_port": self.base_port,
            "keep_models_on_exit": False,
            "model_logs_dir": str(self.root / "model-logs"),
            "env": {},
        }
        self.command("ps", 'cat "$HERE/ps.txt"')
        self.command("lsof", 'cat "$HERE/lsof.txt"')
        self.processes([])
        self.host: FakeHost | None = None
        self.children: list[Plugin] = []
        self.outsiders: list[subprocess.Popen] = []

    @property
    def database(self) -> Path:
        return self.plugin / "data/plugin.db"

    def command(self, name: str, script: str) -> None:
        path = self.commands / name
        path.write_text(
            f'#!/bin/sh\nHERE="{self.commands}"\necho "$0 $*" >> "$HERE/calls.log"\nenv >> "$HERE/env.log"\n{script}\n'
        )
        path.chmod(0o755)

    def calls(self) -> int:
        log = self.commands / "calls.log"
        return len(log.read_text().splitlines()) if log.exists() else 0

    def processes(self, rows: list[tuple[int, str, int]]) -> None:
        """Describe running processes as (pid, command, listening port)."""
        (self.commands / "ps.txt").write_text("".join(f"{pid} {command}\n" for pid, command, _port in rows))
        lines = ["p1", "f1", "n127.0.0.1:1", "TST=LISTEN"]
        for pid, _command, port in rows:
            lines += [f"p{pid}", "f3", f"n127.0.0.1:{port}", "TST=LISTEN"]
        (self.commands / "lsof.txt").write_text("\n".join(lines) + "\n")

    def use_real_processes(self) -> None:
        """Show the plugin real processes, but only those started from this temporary directory.

        Anything else on the computer, such as a model its user is running, stays invisible,
        so no test can list, ask or stop it.
        """
        mine = f"/bin/ps axww -o pid=,command= | /usr/bin/grep -F '{self.root}/' | /usr/bin/grep -v grep"
        self.command("ps", f'case "$*" in "axo pid=,command=") {mine} ;; *) exec /bin/ps "$@";; esac')
        self.command(
            "lsof",
            f"pids=$({mine} | /usr/bin/awk '{{print $1}}' | /usr/bin/paste -sd, -)\n"
            "echo p1; echo f1; echo n127.0.0.1:1; echo TST=LISTEN\n"
            '[ -z "$pids" ] || "$(PATH=/usr/sbin:/usr/bin command -v lsof)" -a -p "$pids" -nP -iTCP -FpnT\ntrue',
        )

    def install_engine(self) -> Path:
        """Put a stand-in inference server into the user's Python environment."""
        folder = self.home / "mlx-env/bin"
        folder.mkdir(parents=True, exist_ok=True)
        program = folder / "mlx_lm.server"
        source = (Path(__file__).resolve().parent / "fake_model_server.py").read_text()
        program.write_text(f"#!{sys.executable}\n{source}")
        program.chmod(0o755)
        return program

    def install_shared_engine(self) -> Path:
        """Put a stand-in for an engine that serves a whole directory from one process."""
        folder = self.home / "mlx-env/bin"
        folder.mkdir(parents=True, exist_ok=True)
        source = (Path(__file__).resolve().parent / "fake_shared_server.py").read_text()
        for name, text in (
            ("omlx-server", f"#!{sys.executable}\n{source}"),
            ("omlx", f'#!/bin/sh\nexec "{folder}/omlx-server" "$@"\n'),
        ):
            (folder / name).write_text(text)
            (folder / name).chmod(0o755)
        return folder / "omlx"

    def launch(self, *arguments: str, program: Path | None = None) -> int:
        """Start a stand-in server from outside the plugin, as another program would."""
        process = subprocess.Popen(
            [str(program or self.install_engine()), *arguments],
            env={"PATH": "/usr/bin:/bin", "HOME": str(self.home)},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.outsiders.append(process)
        return process.pid

    def model_processes(self) -> list[int]:
        """Every live stand-in server that belongs to this directory."""
        listing = subprocess.run(["/bin/ps", "axww", "-o", "pid=,command="], capture_output=True, text=True).stdout
        places = (f"{self.home}/mlx-env/bin/", f"{self.home}/Library/Python/")
        return [int(line.split()[0]) for line in listing.splitlines() if any(place in line for place in places)]

    def add_model(self, name: str, config: dict | None = None, *, file: str = "model.safetensors") -> Path:
        folder = self.models / name
        folder.mkdir(parents=True)
        (folder / file).write_bytes(b"\0" * 4096)
        document = {"model_type": "qwen3", "num_hidden_layers": 40, **(config or {})}
        (folder / "config.json").write_text(json.dumps(document))
        return folder

    def start(self, *, version: str = "0.1.0", active: bool = True, **env: str) -> Plugin:
        plugin = Plugin(self, version, env)
        self.children.append(plugin)
        if active:
            assert plugin.activate("take_over", 1)[0] == 200
        return plugin

    def close(self) -> None:
        for child in self.children:
            child.stop()
        if self.host is not None:
            self.host.close()
        for pid in self.model_processes():
            os.kill(pid, 9)
        for process in self.outsiders:
            process.wait()
        shutil.rmtree(self.root, ignore_errors=True)


class Plugin:
    def __init__(self, machine: Machine, version: str, extra: dict[str, str]):
        port_file = machine.plugin / f"runtime/port-{len(machine.children)}.json"
        port_file.unlink(missing_ok=True)
        env = {
            "PATH": f"{machine.commands}:/usr/bin:/bin:/usr/sbin",
            "HOME": str(machine.plugin),
            "PLUGIN_ID": "local-llm",
            "PLUGIN_VERSION": version,
            "PLUGIN_DATA_DIR": str(machine.plugin / "data"),
            "PLUGIN_CONFIG_DIR": str(machine.plugin / "config"),
            "PLUGIN_LOGS_DIR": str(machine.plugin / "logs"),
            "PLUGIN_BIND_PORT": "0",
            "PLUGIN_PORT_FILE": str(port_file),
            "PLUGIN_PROXY_TOKEN": TOKEN,
            "PLUGIN_MODEL_GATEWAY_CONTROL_TOKEN": CONTROL_TOKEN,
            "PLUGIN_LOCAL_MODELS_CONTEXT": json.dumps(machine.context),
            "PYTHONDONTWRITEBYTECODE": "1",
            **({"PLUGIN_MODEL_GATEWAY_CONTROL_URL": machine.host.url} if machine.host else {}),
            **extra,
        }
        self.log = machine.root / f"plugin-{len(machine.children)}.log"
        with open(self.log, "wb") as log:
            self.process = subprocess.Popen(
                [sys.executable, str(PLUGIN_ROOT / "backend/main.py")],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=log,
            )
        deadline = time.monotonic() + 60
        while not port_file.exists():
            if self.process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(self.log.read_text())
            time.sleep(0.02)
        self.port = json.loads(port_file.read_text())["port"]

    def get(self, path: str):
        return request(self.port, "GET", PREFIX + path)

    def post(self, path: str, body: dict | None = None, *, key: str | None = ""):
        """Send a command under a fresh key; None leaves the key out."""
        key = f"key-{uuid.uuid4().hex}" if key == "" else key
        return request(self.port, "POST", PREFIX + path, body or {}, key=key)

    def finished(self, answer: tuple[int, dict], timeout: float = 90.0) -> dict:
        """Wait for the task a command started and return its final record."""
        status, body = answer
        assert status == 202, body
        return self.settled(body["operation_id"], timeout)

    def settled(self, operation_id: str, timeout: float = 90.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status, row = self.get(f"/operations/{operation_id}")
            assert status == 200, row
            if row["state"] not in ("queued", "running"):
                return row
            time.sleep(0.05)
        raise AssertionError(f"operation did not end: {row}")

    def internal(self, path: str, body: dict | None = None):
        return request(self.port, "POST" if body is not None else "GET", f"/_internal/{path}", body)

    def lifecycle(self, phase: str, epoch: int):
        return self.internal("lifecycle", {"phase": phase, "epoch": epoch})

    def activate(self, phase: str, epoch: int):
        """Ask again while the plugin says it needs longer, as the host does."""
        deadline = time.monotonic() + 30
        while True:
            answer = self.lifecycle(phase, epoch)
            if answer[0] != 503 or time.monotonic() > deadline:
                return answer
            time.sleep(0.1)

    def rescanned_models(self) -> dict:
        assert self.get("/models?refresh=1")[0] == 200
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            status, document = self.get("/models")
            assert status == 200, document
            if not document["refreshing"]:
                return document
            time.sleep(0.05)
        raise AssertionError("rescan did not finish")

    def stop(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()


def wait_until(check, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


def process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class ModelCase(unittest.TestCase):
    """A machine with the stand-in server installed, and what tests about running models need."""

    def setUp(self):
        self.machine = Machine()
        self.addCleanup(self.machine.close)
        self.machine.models = self.machine.root / "plain"
        self.machine.context["models_dirs"] = [str(self.machine.models)]
        self.machine.host = FakeHost()
        self.machine.use_real_processes()
        self.machine.install_engine()
        engine = self.machine.home / "mlx-env/bin/dflash"
        engine.write_text((engine.parent / "mlx_lm.server").read_text())
        engine.chmod(0o755)
        self.ledger = self.machine.plugin / "data/owned-processes.json"

    def ready(self, *names: str, **behaviour):
        for name in names:
            folder = self.machine.add_model(name)
            (folder / "behaviour.json").write_text(json.dumps(behaviour))
        plugin = self.machine.start()
        plugin.rescanned_models()
        return plugin

    def rows(self, plugin) -> dict:
        return {row["name"]: row for row in plugin.rescanned_models()["models"]}

    def seen(self, name: str) -> dict:
        return json.loads((self.machine.models / name / "seen.log").read_text())

    def recorded(self) -> list[dict]:
        return json.loads(self.ledger.read_text())["processes"]

    def owned(self) -> list[dict]:
        """The recorded models; the gateway has a row of its own."""
        return [row for row in self.recorded() if row["role"] == "model"]

    def edit_configuration(self, name: str, **changes) -> None:
        path = self.machine.plugin / "config/models.json"
        document = json.loads(path.read_text())
        next(row for row in document["configs"] if row["config"] == name).update(changes)
        path.write_text(json.dumps(document))

    def refused(self, answer: tuple[int, dict], status: int, reason: str) -> dict:
        self.assertEqual((answer[0], answer[1]["error"]["details"].get("reason")), (status, reason), answer)
        return answer[1]["error"]["details"]
