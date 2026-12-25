"""Read-only Chromium discovery and --remote-debugging-pipe compatibility check."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from .cdp_pipe import CdpPipeClient, sanitize_child_env
from .errors import BrowserEngineError

MACOS_INDEPENDENT_CHROMIUM_CANDIDATES = (
    "/Applications/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)

# System Google Chrome shares LaunchServices bundle identity with the user's browser; keep it last.
MACOS_FALLBACK_CHROMIUM_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)

MACOS_CHROMIUM_CANDIDATES = (
    *MACOS_INDEPENDENT_CHROMIUM_CANDIDATES,
    *MACOS_FALLBACK_CHROMIUM_CANDIDATES,
)

PATH_INDEPENDENT_BINARY_NAMES = (
    "chrome-headless-shell",
    "chromium",
    "chromium-browser",
    "brave-browser",
    "microsoft-edge",
)

PATH_FALLBACK_BINARY_NAMES = (
    "google-chrome",
)

PATH_BINARY_NAMES = (
    *PATH_INDEPENDENT_BINARY_NAMES,
    *PATH_FALLBACK_BINARY_NAMES,
)


@dataclass(frozen=True)
class DiscoveredRuntime:
    """Validated local Chromium executable metadata."""

    executable_path: str
    version: str
    source: str


def _validate_executable_file(raw_path: str) -> str | None:
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None
    candidate = Path(raw_path.strip())
    try:
        resolved = candidate.resolve(strict=True)
    except OSError:
        return None
    if not resolved.is_file() or not os.access(resolved, os.X_OK):
        return None
    return str(resolved)


def scan_chromium_candidates(
    *,
    configured_path: str | None = None,
    platform_name: str | None = None,
    search_paths: Sequence[str] | None = None,
    env_path: str | None = None,
) -> list[tuple[str, str]]:
    """Return read-only ``(executable_path, source)`` candidates without downloading or mutating OS state."""
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    if configured_path:
        valid = _validate_executable_file(configured_path)
        if valid is None:
            raise BrowserEngineError(
                "browser.runtime_not_found",
                "Configured browser executable was not found or is not executable.",
                details={"reason": "configured_path_missing"},
            )
        return [(valid, "configured")]

    plat = platform_name or sys.platform
    raw_candidates: list[tuple[str, str]] = []
    fallback_candidates: list[tuple[str, str]] = []
    if search_paths is not None:
        for item in search_paths:
            raw_candidates.append((item, "scan"))
    elif plat == "darwin":
        for item in MACOS_INDEPENDENT_CHROMIUM_CANDIDATES:
            raw_candidates.append((item, "system_app"))
        home = os.environ.get("HOME")
        if home:
            for item in MACOS_INDEPENDENT_CHROMIUM_CANDIDATES:
                app_rel = item.removeprefix("/Applications/")
                raw_candidates.append((str(Path(home) / "Applications" / app_rel), "user_app"))
        for item in MACOS_FALLBACK_CHROMIUM_CANDIDATES:
            fallback_candidates.append((item, "system_app"))
        if home:
            for item in MACOS_FALLBACK_CHROMIUM_CANDIDATES:
                app_rel = item.removeprefix("/Applications/")
                fallback_candidates.append((str(Path(home) / "Applications" / app_rel), "user_app"))

    effective_path = os.environ.get("PATH", "") if env_path is None else env_path
    for binary in PATH_INDEPENDENT_BINARY_NAMES:
        found = shutil.which(binary, path=effective_path)
        if found:
            raw_candidates.append((found, "path"))
    for binary in PATH_FALLBACK_BINARY_NAMES:
        found = shutil.which(binary, path=effective_path)
        if found:
            fallback_candidates.append((found, "path"))

    for raw, source in [*raw_candidates, *fallback_candidates]:
        valid = _validate_executable_file(raw)
        if valid and valid not in seen:
            seen.add(valid)
            candidates.append((valid, source))
    return candidates


def probe_version_flag(executable_path: str, *, timeout: float = 4.0) -> str:
    """Read Chromium ``--version`` safely with ``shell=False``."""
    try:
        proc = subprocess.run(
            [executable_path, "--version"],
            env=sanitize_child_env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BrowserEngineError(
            "browser.runtime_incompatible",
            f"Browser --version check failed: {type(exc).__name__}",
            details={"reason": "version_probe_failed"},
        ) from exc
    if proc.returncode != 0:
        raise BrowserEngineError(
            "browser.runtime_incompatible",
            "Browser --version exited non-zero.",
            details={"reason": "version_probe_nonzero"},
        )
    out = (proc.stdout or proc.stderr or "").strip()
    return out.splitlines()[0] if out else "unknown"


def build_pipe_probe_args(executable_path: str, profile_dir: str) -> list[str]:
    """Build isolated Chromium probe flags for ``--remote-debugging-pipe`` handshake."""
    return [
        executable_path,
        "--remote-debugging-pipe",
        "--proxy-server=127.0.0.1:9",
        "--proxy-bypass-list=<-loopback>",
        "--use-mock-keychain",
        "--password-store=basic",
        "--disable-sync",
        "--disable-default-apps",
        "--disable-extensions",
        "--disable-component-update",
        "--disable-quic",
        "--disable-features=Translate,OptimizationHints,AsyncDns,DnsOverHttps,PreconnectToSearch,NetworkPrediction",
        "--disable-background-networking",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--enforce-webrtc-ip-permission-check",
        "--headless=new",
        "--no-first-run",
        "--no-default-browser-check",
        f"--user-data-dir={profile_dir}",
        "about:blank",
    ]


def verify_pipe_handshake(executable_path: str, *, timeout: float = 5.0) -> dict[str, str]:
    """Perform a minimal ``--remote-debugging-pipe`` self-check without opening any TCP port."""
    with tempfile.TemporaryDirectory(prefix="sd-browser-probe-") as tmp_profile:
        argv = build_pipe_probe_args(executable_path, tmp_profile)
        client = CdpPipeClient(argv, env=sanitize_child_env(home_override=tmp_profile))
        try:
            client.start()
            res = client.call("Browser.getVersion", timeout=timeout)
        except BrowserEngineError as exc:
            if exc.code != "browser.runtime_incompatible":
                raise BrowserEngineError(
                    "browser.runtime_incompatible",
                    "Browser binary does not support --remote-debugging-pipe.",
                    details={"reason": "remote_debugging_pipe_unsupported"},
                ) from exc
            raise
        finally:
            client.close()
    return {str(k): str(v) for k, v in res.items() if isinstance(v, (str, int, float))}


def discover_compatible_chromium(
    *,
    configured_path: str | None = None,
    platform_name: str | None = None,
    search_paths: Sequence[str] | None = None,
    env_path: str | None = None,
    probe_pipe: bool = True,
) -> DiscoveredRuntime:
    """Discover a local Chromium binary and require ``--remote-debugging-pipe`` support."""
    candidates = scan_chromium_candidates(
        configured_path=configured_path,
        platform_name=platform_name,
        search_paths=search_paths,
        env_path=env_path,
    )
    if not candidates:
        raise BrowserEngineError(
            "browser.runtime_not_found",
            "No supported local Chromium browser was found; external download is disabled.",
            details={"reason": "no_local_chromium"},
        )
    last_incompatible: BrowserEngineError | None = None
    for exe_path, source in candidates:
        try:
            ver = probe_version_flag(exe_path)
            if probe_pipe:
                handshake = verify_pipe_handshake(exe_path)
                ver = handshake.get("product") or ver
            return DiscoveredRuntime(executable_path=exe_path, version=ver, source=source)
        except BrowserEngineError as exc:
            if exc.code == "browser.runtime_incompatible":
                last_incompatible = exc
                continue
            raise
    assert last_incompatible is not None
    raise last_incompatible
