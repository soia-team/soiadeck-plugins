"""In-memory session token store, 0600 UDS MCP gate server, and stdio-to-UDS bridge."""

from __future__ import annotations

import os
from pathlib import Path
import socket
from typing import Any, Callable

from ._vendor.mcp_token_uds_core import (
    ALLOWED_LOOPBACK_HOSTS,
    BaseMcpUdsServer,
    InMemoryTokenStore,
    MAX_REQUEST_LINE_BYTES,
    PROTOCOL_VERSION,
    SessionTokenRecord,
    TCP_LOOPBACK_PREFIX,
    is_tcp_endpoint,
    parse_tcp_loopback_endpoint,
    pop_plugin_bridge_token,
    run_stdio_to_uds,
    uds_roundtrip as _core_uds_roundtrip,
    validate_tcp_loopback_bind_host,
)
from .mcp_tools import McpToolDispatcher

SERVER_INFO = {"name": "soiadeck-browser-host", "version": "0.1.7"}


def _is_posix() -> bool:
    return os.name != "nt"


def _supports_af_unix() -> bool:
    return hasattr(socket, "AF_UNIX")


def _safe_chmod(path: Path, mode: int) -> None:
    if _is_posix():
        os.chmod(path, mode)


class BrowserHostUdsServer(BaseMcpUdsServer):
    """Local AF_UNIX (or Windows loopback TCP fallback) NDJSON server enforcing token validation."""

    def __init__(
        self,
        *,
        dispatcher: McpToolDispatcher,
        token_store: InMemoryTokenStore,
        is_enabled: Callable[[], bool] | None = None,
        socket_dir: Path | None = None,
        socket_path: Path | None = None,
        bridge_token: str = "",
        force_tcp_loopback: bool = False,
        bind_host: str = "127.0.0.1",
    ) -> None:
        super().__init__(
            dispatcher=dispatcher,
            token_store=token_store,
            server_info=SERVER_INFO,
            disabled_error="browser_disabled",
            socket_dir_prefix="sdm-bh-",
            socket_filename="b.sock",
            thread_prefix="browser-host",
            is_enabled=is_enabled,
            socket_dir=socket_dir,
            socket_path=socket_path,
            bridge_token=bridge_token,
            force_tcp_loopback=force_tcp_loopback,
            bind_host=bind_host,
            is_posix_fn=lambda: _is_posix(),
            supports_af_unix_fn=lambda: _supports_af_unix(),
            chmod_fn=lambda path, mode: _safe_chmod(path, mode),
        )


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
    """Read SOIADECK_PLUGIN_BROWSER_MCP_TOKEN (fallback legacy) and purge all SOIADECK_* env vars."""
    return pop_plugin_bridge_token(
        "SOIADECK_PLUGIN_BROWSER_MCP_TOKEN",
        legacy_env="SOIADECK_BROWSER_MCP_TOKEN",
    )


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
    return _core_uds_roundtrip(
        sock_path,
        session_id=session_id,
        agent_id=agent_id,
        profile_id=profile_id,
        token=token,
        method=method,
        params=params,
        supports_af_unix=lambda: _supports_af_unix(),
        socket_factory=socket.socket,
    )


def stdio_to_uds_main(argv: list[str] | None = None) -> int:
    """Stdlib stdio JSON-RPC to AF_UNIX UDS MCP bridge forwarding calls with in-memory token."""
    return run_stdio_to_uds(
        argv,
        description="SoiaDeck browser-host stdio-to-UDS MCP bridge",
        disabled_error="browser_disabled",
        token_getter=pop_bridge_token,
        roundtrip_fn=_uds_roundtrip,
    )


if __name__ == "__main__":
    raise SystemExit(stdio_to_uds_main())
