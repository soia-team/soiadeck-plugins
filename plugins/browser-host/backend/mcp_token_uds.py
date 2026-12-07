"""In-memory session token store, 0600 UDS MCP gate server, and stdio-to-UDS bridge."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import threading
from typing import Any, Callable

from .mcp_tools import McpToolDispatcher

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "soiadeck-browser-host", "version": "0.1.0"}


@dataclass(frozen=True)
class SessionTokenRecord:
    """In-memory bearer token record bound strictly to session, agent, and profile."""

    token: str
    session_id: str
    agent_id: str
    profile_id: str


class InMemoryTokenStore:
    """Stores >=256-bit MCP session tokens solely in process memory with instant revocation."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._tokens: dict[str, SessionTokenRecord] = {}

    def issue(self, session_id: str, agent_id: str, profile_id: str) -> str:
        """Mint or rotate an ephemeral 256-bit URL-safe token for the target session."""
        if not session_id or not agent_id or not profile_id:
            raise ValueError("session_id, agent_id, and profile_id must be non-empty")
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._tokens[session_id] = SessionTokenRecord(
                token=token,
                session_id=session_id,
                agent_id=agent_id,
                profile_id=profile_id,
            )
        return token

    def has_token(self, session_id: str) -> bool:
        """Check whether an active token exists for the session without returning its secret."""
        with self._lock:
            return session_id in self._tokens

    def validate(self, session_id: str, agent_id: str, profile_id: str, presented_token: str) -> bool:
        """Constant-time validation against all bound tuple fields."""
        with self._lock:
            rec = self._tokens.get(session_id)
        if rec is None or not presented_token:
            return False
        return (
            hmac.compare_digest(rec.token, presented_token)
            and hmac.compare_digest(rec.agent_id, agent_id)
            and hmac.compare_digest(rec.profile_id, profile_id)
        )

    def revoke_session(self, session_id: str) -> bool:
        """Immediately revoke any token associated with the session."""
        with self._lock:
            return self._tokens.pop(session_id, None) is not None

    def revoke_all(self) -> None:
        """Clear every active token from memory."""
        with self._lock:
            self._tokens.clear()


class BrowserHostUdsServer:
    """Local 0600 AF_UNIX NDJSON server enforcing token validation and enabled gate."""

    def __init__(
        self,
        *,
        dispatcher: McpToolDispatcher,
        token_store: InMemoryTokenStore,
        is_enabled: Callable[[], bool] | None = None,
        socket_dir: Path | None = None,
        socket_path: Path | None = None,
        bridge_token: str = "",
    ) -> None:
        self._dispatcher = dispatcher
        self._token_store = token_store
        self._is_enabled = is_enabled if is_enabled is not None else (lambda: True)
        self._socket_dir = socket_dir
        self._configured_socket_path = Path(socket_path) if socket_path is not None else None
        self._bridge_token = bridge_token.strip()
        self._owns_dir = socket_dir is None and socket_path is None
        self._sock_path: Path | None = None
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._accept_thread: threading.Thread | None = None
        self._logs: list[str] = []
        self._lock = threading.Lock()

    def _log(self, event: str, **fields: Any) -> None:
        pairs = " ".join(f"{k}={v}" for k, v in sorted(fields.items()) if v is not None)
        line = f"{event} {pairs}".strip()
        with self._lock:
            self._logs.append(line)
            if len(self._logs) > 200:
                del self._logs[:-200]

    @property
    def logs(self) -> list[str]:
        """Return safe English UDS logs with zero tokens."""
        with self._lock:
            return list(self._logs)

    @property
    def socket_path(self) -> str:
        """Return active UDS socket path after start()."""
        if self._sock_path is None:
            raise RuntimeError("UDS server is not running")
        return str(self._sock_path)

    def start(self) -> str:
        """Bind a 0600 AF_UNIX socket inside a 0700 directory and begin accepting requests."""
        if self._sock is not None:
            return str(self._sock_path)
        if self._configured_socket_path is not None:
            sock_path = self._configured_socket_path
            parent_dir = sock_path.parent
            if not parent_dir.exists():
                parent_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            if self._socket_dir is None:
                self._socket_dir = Path(tempfile.mkdtemp(prefix="sdm-bh-"))
            self._socket_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self._socket_dir, 0o700)
            sock_path = self._socket_dir / "b.sock"
        if sock_path.exists():
            sock_path.unlink()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(str(sock_path))
        os.chmod(sock_path, 0o600)
        sock.listen(32)
        sock.settimeout(0.5)
        self._sock = sock
        self._sock_path = sock_path
        self._stop.clear()
        self._accept_thread = threading.Thread(target=self._accept_loop, name="browser-host-uds", daemon=True)
        self._accept_thread.start()
        self._log("uds_started", mode="0600")
        return str(sock_path)

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            threading.Thread(target=self._serve_conn, args=(conn,), daemon=True).start()

    def _serve_conn(self, conn: socket.socket) -> None:
        with conn:
            buf = b""
            while not self._stop.is_set():
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    raw_line, buf = buf.split(b"\n", 1)
                    if not raw_line.strip():
                        continue
                    reply = self._handle_line(raw_line)
                    conn.sendall((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))

    def _handle_line(self, raw_line: bytes) -> dict[str, Any]:
        try:
            req = json.loads(raw_line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {"ok": False, "error": "invalid_request"}
        if not isinstance(req, dict):
            return {"ok": False, "error": "invalid_request"}

        if not self._is_enabled():
            return {"ok": False, "error": "browser_disabled"}

        session_id = str(req.get("session_id", ""))
        agent_id = str(req.get("agent_id", ""))
        profile_id = str(req.get("profile_id", ""))
        token = str(req.get("token", ""))
        if not (session_id and agent_id and profile_id and token):
            self._log("uds_auth_rejected", sid=session_id)
            return {"ok": False, "error": "unauthorized"}
        if self._bridge_token:
            authed = hmac.compare_digest(token, self._bridge_token)
        else:
            authed = self._token_store.validate(session_id, agent_id, profile_id, token)
        if not authed:
            self._log("uds_auth_rejected", sid=session_id)
            return {"ok": False, "error": "unauthorized"}

        method = str(req.get("method", ""))
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        if method == "initialize":
            return {
                "ok": True,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": SERVER_INFO,
                },
            }
        if method == "ping":
            return {"ok": True, "result": {}}
        if method == "tools/list":
            return {"ok": True, "result": {"tools": self._dispatcher.list_tools()}}
        if method == "tools/call":
            tool_name = str(params.get("name", ""))
            arguments = params.get("arguments")
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                return {"ok": False, "error": "invalid_argument"}
            return {"ok": True, "result": self._dispatcher.call_tool(session_id, tool_name, arguments)}
        return {"ok": False, "error": "method_not_implemented"}

    def stop(self) -> None:
        """Stop UDS listener and clean up socket file cleanly."""
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._accept_thread is not None and self._accept_thread.is_alive():
            self._accept_thread.join(timeout=2.0)
            self._accept_thread = None
        if self._sock_path is not None and self._sock_path.exists():
            try:
                self._sock_path.unlink()
            except OSError:
                pass
            self._sock_path = None
        if self._owns_dir and self._socket_dir is not None and self._socket_dir.exists():
            try:
                self._socket_dir.rmdir()
            except OSError:
                pass
        self._token_store.revoke_all()
        self._log("uds_stopped")


def create_workbench_provider_hooks(
    dispatcher: McpToolDispatcher,
) -> tuple[
    Callable[[str, str, str], list[dict[str, Any]]],
    Callable[[str, str, str, str, dict[str, Any]], dict[str, Any]],
]:
    """Build (tool_list_provider, tool_handler) matching WorkbenchMcpProvider signatures."""

    def _tool_list_provider(_session_id: str, _agent_id: str, _profile_id: str) -> list[dict[str, Any]]:
        return dispatcher.list_tools()

    def _tool_handler(
        session_id: str,
        _agent_id: str,
        _profile_id: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        res = dispatcher.call_tool(session_id, tool_name, arguments)
        return {
            "ok": True,
            "content": res.get("content", []),
            "structuredContent": res.get("structuredContent", {}),
            "isError": bool(res.get("isError", False)),
        }

    return _tool_list_provider, _tool_handler


def pop_bridge_token() -> str:
    """Read SOIADECK_BROWSER_MCP_TOKEN once and purge all SOIADECK_* env vars."""
    token = os.environ.pop("SOIADECK_BROWSER_MCP_TOKEN", "").strip()
    for key in [k for k in os.environ if k.startswith("SOIADECK_")]:
        os.environ.pop(key, None)
    return token


def _uds_roundtrip(
    sock_path: str,
    *,
    session_id: str,
    agent_id: str,
    profile_id: str,
    token: str,
    method: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = {
        "session_id": session_id,
        "agent_id": agent_id,
        "profile_id": profile_id,
        "token": token,
        "method": method,
        "params": params or {},
    }
    raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(360.0)
        conn.connect(sock_path)
        conn.sendall(raw)
        buf = b""
        while b"\n" not in buf:
            chunk = conn.recv(65536)
            if not chunk:
                break
            buf += chunk
    if not buf.strip():
        return {"ok": False, "error": "uds_eof"}
    return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))


def _write_rpc(msg: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def stdio_to_uds_main(argv: list[str] | None = None) -> int:
    """Stdlib stdio JSON-RPC to AF_UNIX UDS MCP bridge forwarding calls with in-memory token."""
    parser = argparse.ArgumentParser(description="SoiaDeck browser-host stdio-to-UDS MCP bridge")
    parser.add_argument("--socket", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--agent-id", required=True)
    parser.add_argument("--profile-id", required=True)
    args = parser.parse_args(argv)
    token = pop_bridge_token()

    for line in sys.stdin:
        text = line.strip()
        if not text:
            continue
        try:
            req = json.loads(text)
        except json.JSONDecodeError:
            _write_rpc({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        req_id = req.get("id")
        method = str(req.get("method", ""))
        params = req.get("params") if isinstance(req.get("params"), dict) else {}
        if method == "notifications/initialized" or req_id is None:
            continue
        if not token:
            _write_rpc(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32002, "message": "Missing bridge token", "data": {"code": "unauthorized"}},
                }
            )
            continue
        reply = _uds_roundtrip(
            args.socket,
            session_id=args.session_id,
            agent_id=args.agent_id,
            profile_id=args.profile_id,
            token=token,
            method=method,
            params=params,
        )
        if reply.get("ok"):
            _write_rpc({"jsonrpc": "2.0", "id": req_id, "result": reply.get("result", {})})
        else:
            code_str = str(reply.get("error", "unauthorized"))
            rpc_code = -32001 if code_str == "browser_disabled" else (-32601 if code_str == "method_not_implemented" else -32002)
            _write_rpc(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": rpc_code, "message": code_str, "data": {"code": code_str}},
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(stdio_to_uds_main())
