"""In-memory session token store, 0600 UDS MCP server, and stdio-to-UDS bridge."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ._vendor.mcp_token_uds_core import (
    BaseMcpUdsServer,
    InMemoryTokenStore,
    PROTOCOL_VERSION,
    SessionTokenRecord,
    pop_plugin_bridge_token,
    run_stdio_to_uds,
    uds_roundtrip as _core_uds_roundtrip,
)
from .mcp_tools import IosSimMcpDispatcher

SERVER_INFO = {"name": "soiadeck-ios-simulator", "version": "0.1.1"}


class IosSimUdsServer(BaseMcpUdsServer):
    """Local 0600 AF_UNIX NDJSON server enforcing token validation."""

    def __init__(
        self,
        *,
        dispatcher: IosSimMcpDispatcher,
        token_store: InMemoryTokenStore,
        is_enabled: Callable[[], bool] | None = None,
        socket_dir: Path | None = None,
        socket_path: Path | None = None,
        bridge_token: str = "",
    ) -> None:
        super().__init__(
            dispatcher=dispatcher,
            token_store=token_store,
            server_info=SERVER_INFO,
            disabled_error="simulator_disabled",
            socket_dir_prefix="sdm-ios-",
            socket_filename="mcp.sock",
            thread_prefix="ios-sim",
            is_enabled=is_enabled,
            socket_dir=socket_dir,
            socket_path=socket_path,
            bridge_token=bridge_token,
        )


def pop_bridge_token() -> str:
    """Read SOIADECK_PLUGIN_IOS_SIM_MCP_TOKEN (fallback legacy) and purge all SOIADECK_* env vars."""
    return pop_plugin_bridge_token(
        "SOIADECK_PLUGIN_IOS_SIM_MCP_TOKEN",
        legacy_env="SOIADECK_IOS_SIM_MCP_TOKEN",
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
    )


def stdio_to_uds_main(argv: list[str] | None = None) -> int:
    """Stdlib stdio JSON-RPC to AF_UNIX UDS MCP bridge."""
    return run_stdio_to_uds(
        argv,
        description="SoiaDeck ios-simulator stdio-to-UDS MCP bridge",
        disabled_error="simulator_disabled",
        token_getter=pop_bridge_token,
        roundtrip_fn=_uds_roundtrip,
    )


if __name__ == "__main__":
    raise SystemExit(stdio_to_uds_main())
