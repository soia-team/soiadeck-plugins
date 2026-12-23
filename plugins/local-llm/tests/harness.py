"""Start the real plugin process against a temporary home, with stand-in system commands."""

from __future__ import annotations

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
import urllib.error
import urllib.request

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
TOKEN = "proxy-credential-for-tests"
CONTROL_TOKEN = "control-credential-for-tests"
PREFIX = "/api/plugins/local-llm"
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def free_port() -> int:
    """Pick a base whose next ports are likely free and never one the host reserves."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return port if 25000 <= port <= 65000 else free_port()


def request(port: int, method: str, path: str, body: dict | None = None, *, token: str | None = TOKEN):
    headers = {"X-Request-Id": "req-1"}
    if token is not None:
        headers["X-SoiaDeck-Proxy-Token"] = token
    data = json.dumps(body).encode() if body is not None else None
    call = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method, headers=headers)
    try:
        with _OPENER.open(call, timeout=30) as reply:
            return reply.status, json.loads(reply.read())
    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read())


class FakeServer:
    """A loopback JSON server; *routes* maps a path without its query to a document."""

    def __init__(self, routes: dict[str, object]):
        self.seen: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def _answer(self):
                size = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(size)
                outer.seen.append(self.path)
                document = routes.get(self.path.split("?")[0])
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
        self.children: list[Plugin] = []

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
            assert plugin.lifecycle("take_over", 1)[0] == 200
        return plugin

    def close(self) -> None:
        for child in self.children:
            child.stop()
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
            "PLUGIN_BIND_PORT": "0",
            "PLUGIN_PORT_FILE": str(port_file),
            "PLUGIN_PROXY_TOKEN": TOKEN,
            "PLUGIN_MODEL_GATEWAY_CONTROL_TOKEN": CONTROL_TOKEN,
            "PLUGIN_LOCAL_MODELS_CONTEXT": json.dumps(machine.context),
            "PYTHONDONTWRITEBYTECODE": "1",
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
        deadline = time.monotonic() + 20
        while not port_file.exists():
            if self.process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(self.log.read_text())
            time.sleep(0.02)
        self.port = json.loads(port_file.read_text())["port"]

    def get(self, path: str):
        return request(self.port, "GET", PREFIX + path)

    def internal(self, path: str, body: dict | None = None):
        return request(self.port, "POST" if body is not None else "GET", f"/_internal/{path}", body)

    def lifecycle(self, phase: str, epoch: int):
        return self.internal("lifecycle", {"phase": phase, "epoch": epoch})

    def rescanned_models(self) -> dict:
        assert self.get("/models?refresh=1")[0] == 200
        deadline = time.monotonic() + 20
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


def wait_until(check, timeout: float = 10.0) -> bool:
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
