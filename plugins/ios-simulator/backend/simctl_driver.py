"""Pure-stdlib xcrun simctl backend, macOS input driver, and log query validator."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Protocol
from urllib.parse import urlsplit

from .errors import SimulatorError
from .image_utils import sanitized_subprocess_env

_LOG = logging.getLogger("ios_simulator.simctl")

_RUNTIME_PREFIX = "com.apple.CoreSimulator.SimRuntime."
_UDID_RE = re.compile(r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$")
_LOG_LAST_RE = re.compile(r"^([1-9]\d{0,3})([smh])$")
_BUNDLE_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]*(?:\.[A-Za-z0-9-]+)+$")
_MAX_LOG_LIMIT = 500
_MAX_LOG_BYTES = 128 * 1024
_MAX_PREDICATE_LEN = 256


def is_valid_udid(udid: str) -> bool:
    return bool(_UDID_RE.fullmatch(udid.strip()))


def infer_device_family(name: str, device_type_id: str = "") -> str:
    lower_name = name.lower()
    lower_type = device_type_id.lower()
    if "ipad" in lower_name or "ipad" in lower_type:
        return "ipad"
    return "iphone"


def parse_os_version(runtime: str, device_name: str = "") -> str:
    """Parse CoreSimulator runtime ID into display OS version string."""
    raw = runtime.strip()
    if raw.startswith(_RUNTIME_PREFIX):
        raw = raw[len(_RUNTIME_PREFIX) :]
    match = re.match(r"^([A-Za-z]+)-(\d+(?:-\d+)*)$", raw)
    if not match:
        return runtime.strip() or "Unknown"
    os_name, ver_part = match.group(1), match.group(2).replace("-", ".")
    if os_name == "iOS" and "ipad" in device_name.lower():
        os_name = "iPadOS"
    return f"{os_name} {ver_part}"


def infer_screen_dimensions(name: str, device_family: str) -> tuple[int, int]:
    """Return representative pixel dimensions before the first live frame updates them."""
    if device_family == "ipad":
        if "13" in name or "12.9" in name:
            return 2064, 2752
        if "mini" in name.lower():
            return 1488, 2266
        return 1668, 2388
    lower = name.lower()
    if "pro max" in lower or "plus" in lower:
        return 1320, 2868
    if "se" in lower:
        return 750, 1334
    if "air" in lower:
        return 1260, 2736
    return 1206, 2622


def validate_log_query(
    *,
    last: str | None = None,
    limit: int | str | None = None,
    predicate: str | None = None,
) -> tuple[str, int, str | None]:
    """Allowlist-validate simulator log query arguments without shell interpolation."""
    clean_last = (last or "30s").strip()
    match = _LOG_LAST_RE.fullmatch(clean_last)
    if not match:
        raise SimulatorError(
            "request.invalid_payload",
            "Query parameter 'last' must match ^\\d+[smh]$ (for example 30s, 5m, 1h).",
            http_status=400,
        )
    value = int(match.group(1))
    if value > 3600:
        raise SimulatorError(
            "request.invalid_payload",
            "Query parameter 'last' value is out of allowed range.",
            http_status=400,
        )
    if limit is None:
        clean_limit = 100
    else:
        if isinstance(limit, bool):
            raise SimulatorError("request.invalid_payload", "Query parameter 'limit' must be an integer.", http_status=400)
        try:
            clean_limit = int(limit)
        except (TypeError, ValueError) as exc:
            raise SimulatorError("request.invalid_payload", "Query parameter 'limit' must be an integer.", http_status=400) from exc
        if not (1 <= clean_limit <= _MAX_LOG_LIMIT):
            raise SimulatorError(
                "request.invalid_payload",
                f"Query parameter 'limit' must be between 1 and {_MAX_LOG_LIMIT}.",
                http_status=400,
            )
    clean_predicate: str | None = None
    if predicate is not None:
        raw_pred = str(predicate).strip()
        if not raw_pred:
            clean_predicate = None
        elif len(raw_pred) > _MAX_PREDICATE_LEN or any(ch in raw_pred for ch in ("\x00", "\r", "\n")):
            raise SimulatorError(
                "request.invalid_payload",
                "Query parameter 'predicate' is invalid or exceeds maximum length.",
                http_status=400,
            )
        else:
            clean_predicate = raw_pred
    return clean_last, clean_limit, clean_predicate


_ALLOWED_OPEN_URL_SCHEMES = frozenset({"http", "https"})
_BLOCKED_OPEN_URL_HOSTS = frozenset({"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"})
_PROTECTED_HOST_PORTS = frozenset({5173, 9333, 21005, 21010, 21011, 21998, 21999})


def _is_blocked_open_url_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(
        addr.is_loopback
        or addr.is_private
        or addr.is_link_local
        or addr.is_unspecified
        or addr.is_multicast
        or addr.is_reserved
    )


def _is_blocked_open_url_host(raw_host: str) -> bool:
    host = raw_host.strip().lower().rstrip(".")
    if not host:
        return True
    if host in _BLOCKED_OPEN_URL_HOSTS or host.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(host.split("%", 1)[0])
        return _is_blocked_open_url_ip(ip)
    except ValueError:
        pass
    try:
        packed = socket.inet_aton(host)
        ip = ipaddress.IPv4Address(packed)
        return _is_blocked_open_url_ip(ip)
    except OSError:
        pass
    return False


def validate_open_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned or len(cleaned) > 2048 or any(ch in cleaned for ch in ("\x00", "\r", "\n")):
        raise SimulatorError("request.invalid_payload", "URL is invalid.", http_status=400)
    parsed = urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_OPEN_URL_SCHEMES:
        raise SimulatorError("request.invalid_payload", "Only http and https URLs are allowed.", http_status=400)
    try:
        port = parsed.port
    except ValueError as exc:
        raise SimulatorError("request.invalid_payload", "URL port is invalid.", http_status=400) from exc
    if port is not None and port in _PROTECTED_HOST_PORTS:
        raise SimulatorError("request.invalid_payload", "URL targets a protected host port.", http_status=400)
    hostname = parsed.hostname
    if not hostname or _is_blocked_open_url_host(hostname):
        raise SimulatorError(
            "request.invalid_payload",
            "URL host is blocked (loopback and private network targets are forbidden).",
            http_status=400,
        )
    return cleaned


def validate_bundle_id(bundle_id: str) -> str:
    cleaned = bundle_id.strip()
    if not _BUNDLE_ID_RE.fullmatch(cleaned) or len(cleaned) > 256:
        raise SimulatorError("request.invalid_payload", "Invalid app bundle identifier.", http_status=400)
    return cleaned


class SimulatorInputDriver(Protocol):
    """Replaceable input driver port for tap, swipe, text, and hardware keys."""

    def tap(self, udid: str, x_norm: float, y_norm: float) -> dict[str, Any]: ...

    def swipe(
        self,
        udid: str,
        from_x: float,
        from_y: float,
        to_x: float,
        to_y: float,
        duration_ms: int,
    ) -> dict[str, Any]: ...

    def type_text(self, udid: str, text: str, *, submit: bool = False) -> dict[str, Any]: ...

    def press_key(self, udid: str, key: str) -> dict[str, Any]: ...


class SimulatorBackendPort(Protocol):
    """Abstract simulator engine operations for real xcrun simctl and test fakes."""

    def probe_runtime(self) -> dict[str, Any]: ...

    def list_devices(self, *, refresh: bool = False) -> list[dict[str, Any]]: ...

    def boot_device(self, udid: str, *, timeout_s: float = 120.0) -> None: ...

    def shutdown_device(self, udid: str, *, timeout_s: float = 30.0) -> None: ...

    def screenshot(self, udid: str, *, fmt: str = "png", timeout_s: float = 15.0) -> bytes: ...

    def start_recording(self, udid: str, output_path: Path) -> tuple[subprocess.Popen[bytes], list[str]]: ...

    def stop_recording(self, proc: subprocess.Popen[bytes], *, timeout_s: float = 10.0) -> None: ...

    def set_appearance(self, udid: str, appearance: str) -> None: ...

    def open_url(self, udid: str, url: str) -> None: ...

    def launch_app(self, udid: str, bundle_id: str) -> dict[str, Any]: ...

    def terminate_app(self, udid: str, bundle_id: str) -> None: ...

    def pbcopy(self, udid: str, text: str) -> None: ...

    def read_logs(
        self,
        udid: str,
        *,
        last: str = "30s",
        limit: int = 100,
        predicate: str | None = None,
        timeout_s: float = 15.0,
    ) -> dict[str, Any]: ...


def select_simulator_window_index(
    window_titles: list[str],
    *,
    udid: str,
    device_name: str | None = None,
    os_version: str | None = None,
) -> int:
    """Select the 1-based Simulator window index matching udid or fail closed."""
    if not window_titles:
        raise ValueError("simulator_window_missing")
    clean_udid = udid.strip().lower()
    clean_name = (device_name or "").strip().lower()
    clean_os = (os_version or "").strip().lower()

    candidate_sets: list[list[int]] = []
    if clean_udid:
        udid_re = re.compile(rf"(?<![0-9a-f-]){re.escape(clean_udid)}(?![0-9a-f-])")
        candidate_sets.append(
            [i + 1 for i, title in enumerate(window_titles) if udid_re.search(title.lower()) is not None]
        )
    if clean_name and clean_os:
        exact_re = re.compile(rf"^{re.escape(clean_name)}\s+[—–-]\s+{re.escape(clean_os)}$")
        qualified_re = re.compile(rf"^{re.escape(clean_name)}\s+[—–-]\s+{re.escape(clean_os)}\s+[\(\[].*$")
        candidate_sets.append(
            [
                i + 1
                for i, title in enumerate(window_titles)
                if exact_re.fullmatch(title.strip().lower()) is not None
            ]
        )
        candidate_sets.append(
            [
                i + 1
                for i, title in enumerate(window_titles)
                if qualified_re.fullmatch(title.strip().lower()) is not None
            ]
        )
    if clean_name:
        if clean_os:
            candidate_sets.append(
                [
                    i + 1
                    for i, title in enumerate(window_titles)
                    if title.strip().lower() == clean_name
                ]
            )
        else:
            name_with_suffix_re = re.compile(rf"^{re.escape(clean_name)}(?:\s+[—–-]\s+.+)?$")
            candidate_sets.append(
                [
                    i + 1
                    for i, title in enumerate(window_titles)
                    if name_with_suffix_re.fullmatch(title.strip().lower()) is not None
                ]
            )

    for matches in candidate_sets:
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError("simulator_window_ambiguous")
    raise ValueError("simulator_window_missing")


class MacosSimulatorInputDriver:
    """macOS Simulator.app input driver using simctl pbcopy and optional osascript events."""

    def __init__(self, backend: SimulatorBackendPort) -> None:
        self._backend = backend

    def _run_osascript(self, script: str, *, timeout_s: float = 5.0) -> tuple[int, str, str]:
        if sys.platform != "darwin":
            raise SimulatorError(
                "ios_simulator.input_unavailable",
                "Simulator GUI input is only supported on macOS.",
                http_status=501,
            )
        osascript = shutil.which("osascript")
        if not osascript:
            raise SimulatorError(
                "ios_simulator.input_unavailable",
                "osascript is unavailable on this host.",
                http_status=503,
            )
        try:
            proc = subprocess.run(
                [osascript, "-e", script],
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
                shell=False,
                env=sanitized_subprocess_env(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise SimulatorError(
                "ios_simulator.input_unavailable",
                "Failed to invoke Simulator GUI input helper.",
                http_status=503,
                details={"error": type(exc).__name__},
            ) from exc
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    def _unavailable(self, detail: str, *, clipboard_copied: bool = False) -> SimulatorError:
        details: dict[str, Any] = {"reason": detail[:240]}
        if clipboard_copied:
            details["clipboard_copied"] = True
        return SimulatorError(
            "ios_simulator.input_unavailable",
            "macOS Accessibility permission or an active Simulator window is required for GUI input.",
            http_status=503,
            retryable=True,
            details=details,
        )

    def _lookup_device_identity(self, udid: str) -> tuple[str | None, str | None]:
        try:
            devices = self._backend.list_devices(refresh=False)
        except SimulatorError:
            return None, None
        target = udid.strip().lower()
        for entry in devices:
            if str(entry.get("udid") or "").strip().lower() == target:
                name = str(entry.get("name") or "").strip() or None
                os_version = str(entry.get("os_version") or "").strip() or None
                return name, os_version
        return None, None

    def _window_match(self, udid: str) -> tuple[int, int, int, int, int]:
        """Return (window_index_1based, x, y, w, h) matching udid or fail closed."""
        script = (
            'tell application "System Events"\n'
            '  if not (exists process "Simulator") then error "simulator_window_missing"\n'
            '  tell process "Simulator"\n'
            '    set winCount to count of windows\n'
            '    if winCount = 0 then error "simulator_window_missing"\n'
            '    set rows to ""\n'
            '    repeat with i from 1 to winCount\n'
            '      set w to window i\n'
            '      set p to position of w\n'
            '      set s to size of w\n'
            '      set t to ""\n'
            '      try\n'
            '        set t to (name of w as text)\n'
            '      end try\n'
            '      set rows to rows & (i as text) & "\\t" & (item 1 of p as text) & "\\t" & (item 2 of p as text) & "\\t" & (item 1 of s as text) & "\\t" & (item 2 of s as text) & "\\t" & t & "\\n"\n'
            '    end repeat\n'
            '    return rows\n'
            '  end tell\n'
            'end tell'
        )
        rc, out, err = self._run_osascript(script)
        if rc != 0:
            raise self._unavailable(err or out or "window_bounds_failed")
        parsed_rows: list[tuple[int, int, int, int, str]] = []
        for raw_line in out.splitlines():
            line = raw_line.strip("\r")
            if not line:
                continue
            parts = line.split("\t", 5)
            if len(parts) < 6:
                continue
            try:
                x, y, w, h = (int(float(parts[k])) for k in (1, 2, 3, 4))
            except ValueError:
                continue
            parsed_rows.append((x, y, w, h, parts[5]))
        if not parsed_rows:
            raise self._unavailable("unexpected_window_bounds")
        device_name, os_version = self._lookup_device_identity(udid)
        try:
            win_idx = select_simulator_window_index(
                [row[4] for row in parsed_rows],
                udid=udid,
                device_name=device_name,
                os_version=os_version,
            )
        except ValueError as exc:
            raise self._unavailable(str(exc)) from exc
        x, y, w, h, _title = parsed_rows[win_idx - 1]
        if w <= 0 or h <= 0:
            raise self._unavailable("empty_window_bounds")
        return win_idx, x, y, w, h

    def _window_bounds(self, udid: str) -> tuple[int, int, int, int]:
        _idx, x, y, w, h = self._window_match(udid)
        return x, y, w, h

    def _focus_window_script(self, win_idx: int) -> str:
        return (
            '  set frontmost of process "Simulator" to true\n'
            '  tell process "Simulator"\n'
            f'    try\n      perform action "AXRaise" of window {win_idx}\n    end try\n'
            '  end tell\n'
        )

    def tap(self, udid: str, x_norm: float, y_norm: float) -> dict[str, Any]:
        win_idx, wx, wy, ww, wh = self._window_match(udid)
        tx = int(round(wx + max(0.0, min(1.0, x_norm)) * ww))
        ty = int(round(wy + max(0.0, min(1.0, y_norm)) * wh))
        script = (
            'tell application "System Events"\n'
            f"{self._focus_window_script(win_idx)}"
            f'  click at {{{tx}, {ty}}}\n'
            'end tell'
        )
        rc, _out, err = self._run_osascript(script)
        if rc != 0:
            raise self._unavailable(err or "tap_failed")
        return {"ok": True, "udid": udid, "window_index": win_idx, "x": tx, "y": ty, "x_norm": x_norm, "y_norm": y_norm}

    def swipe(
        self,
        udid: str,
        from_x: float,
        from_y: float,
        to_x: float,
        to_y: float,
        duration_ms: int,
    ) -> dict[str, Any]:
        del udid, from_x, from_y, to_x, to_y, duration_ms
        raise SimulatorError(
            "ios_simulator.swipe_unsupported",
            "Swipe drag gesture is not supported by the macOS osascript input driver.",
            http_status=501,
        )

    def type_text(self, udid: str, text: str, *, submit: bool = False) -> dict[str, Any]:
        # Copy via simctl first so text transfer still works when GUI pasting lacks TCC permission.
        self._backend.pbcopy(udid, text)
        win_idx, _wx, _wy, _ww, _wh = self._window_match(udid)
        submit_line = '  key code 36\n' if submit else ""
        script = (
            'tell application "System Events"\n'
            '  if not (exists process "Simulator") then error "simulator_window_missing"\n'
            f"{self._focus_window_script(win_idx)}"
            '  keystroke "v" using {command down}\n'
            f"{submit_line}"
            'end tell'
        )
        rc, _out, err = self._run_osascript(script)
        if rc != 0:
            raise self._unavailable(err or "paste_failed", clipboard_copied=True)
        return {"ok": True, "udid": udid, "window_index": win_idx, "clipboard_copied": True, "submitted": bool(submit), "char_len": len(text)}

    def press_key(self, udid: str, key: str) -> dict[str, Any]:
        commands = {
            "home": 'keystroke "h" using {command down, shift down}',
            "lock": 'keystroke "l" using {command down}',
            "return": "key code 36",
            "backspace": "key code 51",
        }
        cmd = commands.get(key)
        if not cmd:
            raise SimulatorError("request.invalid_payload", f"Unsupported key: {key}", http_status=400)
        win_idx, _wx, _wy, _ww, _wh = self._window_match(udid)
        script = (
            'tell application "System Events"\n'
            '  if not (exists process "Simulator") then error "simulator_window_missing"\n'
            f"{self._focus_window_script(win_idx)}"
            f"  {cmd}\n"
            'end tell'
        )
        rc, _out, err = self._run_osascript(script)
        if rc != 0:
            raise self._unavailable(err or "key_failed")
        return {"ok": True, "udid": udid, "window_index": win_idx, "key": key}


class XcrunSimctlBackend:
    """Pure-stdlib wrapper around macOS xcrun simctl with shell=False and stripped env."""

    def __init__(self, *, cache_ttl_s: float = 2.0) -> None:
        self._cache_ttl_s = max(0.2, float(cache_ttl_s))
        self._cache_lock = threading.Lock()
        self._cached_devices: list[dict[str, Any]] | None = None
        self._cached_at = 0.0

    def _xcrun_path(self) -> str | None:
        if sys.platform != "darwin":
            return None
        return shutil.which("xcrun")

    def _run_simctl(
        self,
        args: list[str],
        *,
        timeout_s: float = 15.0,
        input_bytes: bytes | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[bytes]:
        xcrun = self._xcrun_path()
        if not xcrun:
            if sys.platform != "darwin":
                raise SimulatorError(
                    "ios_simulator.platform_unsupported",
                    "iOS Simulator requires macOS with Xcode command-line tools.",
                    http_status=503,
                )
            raise SimulatorError(
                "ios_simulator.xcode_unavailable",
                "xcrun is not available on this host.",
                http_status=503,
            )
        cmd = [xcrun, "simctl", *args]
        try:
            proc = subprocess.run(
                cmd,
                input=input_bytes,
                capture_output=True,
                timeout=timeout_s,
                check=False,
                shell=False,
                env=sanitized_subprocess_env(),
            )
        except subprocess.TimeoutExpired as exc:
            raise SimulatorError(
                "ios_simulator.timeout",
                f"simctl command timed out after {timeout_s:.1f}s.",
                http_status=504,
                retryable=True,
                details={"subcommand": args[0] if args else ""},
            ) from exc
        except OSError as exc:
            raise SimulatorError(
                "ios_simulator.simctl_failed",
                f"Failed to execute xcrun simctl: {type(exc).__name__}",
                http_status=503,
            ) from exc
        if check and proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").strip()
            raise SimulatorError(
                "ios_simulator.simctl_failed",
                stderr[:300] or f"simctl {args[0] if args else ''} exited with {proc.returncode}",
                http_status=502,
                details={"returncode": proc.returncode, "subcommand": args[0] if args else ""},
            )
        return proc

    def probe_runtime(self) -> dict[str, Any]:
        if sys.platform != "darwin":
            return {
                "state": "noxcode",
                "platform_supported": False,
                "xcode_available": False,
                "simctl_available": False,
                "simctl_path": None,
                "device_count": 0,
                "error_code": "ios_simulator.platform_unsupported",
                "message": "iOS Simulator is only supported on macOS.",
            }
        xcrun = self._xcrun_path()
        if not xcrun:
            return {
                "state": "noxcode",
                "platform_supported": True,
                "xcode_available": False,
                "simctl_available": False,
                "simctl_path": None,
                "device_count": 0,
                "error_code": "ios_simulator.xcode_unavailable",
                "message": "xcrun was not found.",
            }
        try:
            devices = self.list_devices(refresh=False)
        except SimulatorError as exc:
            msg = exc.message
            is_missing_xcode = "xcode" in msg.lower() or "developer" in msg.lower() or "tool 'simctl'" in msg.lower()
            return {
                "state": "noxcode" if is_missing_xcode else "fail",
                "platform_supported": True,
                "xcode_available": not is_missing_xcode,
                "simctl_available": False,
                "simctl_path": xcrun,
                "device_count": 0,
                "error_code": "ios_simulator.xcode_unavailable" if is_missing_xcode else exc.code,
                "message": msg,
            }
        if not devices:
            return {
                "state": "nosim",
                "platform_supported": True,
                "xcode_available": True,
                "simctl_available": True,
                "simctl_path": xcrun,
                "device_count": 0,
                "error_code": "ios_simulator.no_devices",
                "message": "No available iOS simulators were found.",
            }
        return {
            "state": "ok",
            "platform_supported": True,
            "xcode_available": True,
            "simctl_available": True,
            "simctl_path": xcrun,
            "device_count": len(devices),
            "error_code": None,
            "message": "Ready",
        }

    def list_devices(self, *, refresh: bool = False) -> list[dict[str, Any]]:
        now = time.monotonic()
        with self._cache_lock:
            if not refresh and self._cached_devices is not None and (now - self._cached_at) < self._cache_ttl_s:
                return [dict(item) for item in self._cached_devices]
        proc = self._run_simctl(["list", "devices", "available", "-j"], timeout_s=10.0)
        try:
            doc = json.loads(proc.stdout.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise SimulatorError("ios_simulator.simctl_failed", "Failed to parse simctl device list JSON.", http_status=502) from exc
        raw_groups = doc.get("devices")
        if not isinstance(raw_groups, dict):
            return []
        devices: list[dict[str, Any]] = []
        for runtime, items in raw_groups.items():
            if not isinstance(items, list):
                continue
            for entry in items:
                if not isinstance(entry, dict):
                    continue
                udid = str(entry.get("udid") or "").strip()
                name = str(entry.get("name") or "").strip()
                if not udid or not name:
                    continue
                is_available = bool(entry.get("isAvailable", True))
                if not is_available:
                    continue
                device_type_id = str(entry.get("deviceTypeIdentifier") or "")
                family = infer_device_family(name, device_type_id)
                width, height = infer_screen_dimensions(name, family)
                devices.append(
                    {
                        "udid": udid,
                        "name": name,
                        "runtime": str(runtime),
                        "os_version": parse_os_version(str(runtime), name),
                        "state": str(entry.get("state") or "Shutdown"),
                        "is_available": is_available,
                        "device_family": family,
                        "screen_width": width,
                        "screen_height": height,
                    }
                )
        with self._cache_lock:
            self._cached_devices = [dict(item) for item in devices]
            self._cached_at = time.monotonic()
        return devices

    def invalidate_cache(self) -> None:
        with self._cache_lock:
            self._cached_devices = None
            self._cached_at = 0.0

    def boot_device(self, udid: str, *, timeout_s: float = 120.0) -> None:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        proc = self._run_simctl(["boot", udid], timeout_s=30.0, check=False)
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").lower()
            if "current state: booted" not in stderr and "unable to boot device in current state: booted" not in stderr:
                raise SimulatorError(
                    "ios_simulator.simctl_failed",
                    proc.stderr.decode("utf-8", errors="replace").strip()[:300] or "Failed to boot simulator.",
                    http_status=502,
                )
        self._run_simctl(["bootstatus", udid, "-b"], timeout_s=timeout_s)
        self.invalidate_cache()

    def shutdown_device(self, udid: str, *, timeout_s: float = 30.0) -> None:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        proc = self._run_simctl(["shutdown", udid], timeout_s=timeout_s, check=False)
        if proc.returncode != 0:
            stderr = proc.stderr.decode("utf-8", errors="replace").lower()
            if "current state: shutdown" not in stderr:
                raise SimulatorError(
                    "ios_simulator.simctl_failed",
                    proc.stderr.decode("utf-8", errors="replace").strip()[:300] or "Failed to shutdown simulator.",
                    http_status=502,
                )
        self.invalidate_cache()

    def screenshot(self, udid: str, *, fmt: str = "png", timeout_s: float = 15.0) -> bytes:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        clean_fmt = "jpeg" if fmt == "jpeg" else "png"
        ext = ".jpg" if clean_fmt == "jpeg" else ".png"
        # Newer Xcode simctl treats "-" as a literal filename instead of stdout.
        with tempfile.TemporaryDirectory(prefix="sdm-ios-shot-") as tmp:
            out_path = Path(tmp) / f"frame{ext}"
            self._run_simctl(["io", udid, "screenshot", f"--type={clean_fmt}", str(out_path)], timeout_s=timeout_s)
            if not out_path.is_file():
                raise SimulatorError("ios_simulator.simctl_failed", "simctl did not produce a screenshot file.", http_status=502)
            data = out_path.read_bytes()
        if not data:
            raise SimulatorError("ios_simulator.simctl_failed", "simctl returned an empty screenshot buffer.", http_status=502)
        return data

    def start_recording(self, udid: str, output_path: Path) -> tuple[subprocess.Popen[bytes], list[str]]:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        xcrun = self._xcrun_path()
        if not xcrun:
            raise SimulatorError("ios_simulator.xcode_unavailable", "xcrun is not available.", http_status=503)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        argv = [xcrun, "simctl", "io", udid, "recordVideo", "--codec=h264", "--force", str(output_path)]
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                start_new_session=True,
                env=sanitized_subprocess_env(),
            )
        except OSError as exc:
            raise SimulatorError("ios_simulator.simctl_failed", f"Failed to start recordVideo: {type(exc).__name__}", http_status=502) from exc
        return proc, argv

    def stop_recording(self, proc: subprocess.Popen[bytes], *, timeout_s: float = 10.0) -> None:
        try:
            if proc.poll() is not None:
                return
            # SIGINT lets simctl finalize the MP4 container headers cleanly.
            try:
                os.killpg(proc.pid, signal.SIGINT)
            except OSError:
                pass
            try:
                proc.wait(timeout=timeout_s)
                return
            except subprocess.TimeoutExpired:
                pass
            for sig in (signal.SIGTERM, signal.SIGKILL):
                if proc.poll() is not None:
                    return
                try:
                    os.killpg(proc.pid, sig)
                except OSError:
                    return
                try:
                    proc.wait(timeout=2.0)
                    return
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.stderr is not None:
                try:
                    proc.stderr.close()
                except OSError:
                    pass

    def set_appearance(self, udid: str, appearance: str) -> None:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        if appearance not in ("light", "dark"):
            raise SimulatorError("request.invalid_payload", "appearance must be light or dark.", http_status=400)
        self._run_simctl(["ui", udid, "appearance", appearance], timeout_s=10.0)

    def open_url(self, udid: str, url: str) -> None:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        clean_url = validate_open_url(url)
        self._run_simctl(["openurl", udid, clean_url], timeout_s=15.0)

    def launch_app(self, udid: str, bundle_id: str) -> dict[str, Any]:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        clean_bundle = validate_bundle_id(bundle_id)
        proc = self._run_simctl(["launch", udid, clean_bundle], timeout_s=20.0)
        output = proc.stdout.decode("utf-8", errors="replace").strip()
        return {"ok": True, "udid": udid, "bundle_id": clean_bundle, "output": output[:240]}

    def terminate_app(self, udid: str, bundle_id: str) -> None:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        clean_bundle = validate_bundle_id(bundle_id)
        self._run_simctl(["terminate", udid, clean_bundle], timeout_s=15.0)

    def pbcopy(self, udid: str, text: str) -> None:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        self._run_simctl(["pbcopy", udid], input_bytes=text.encode("utf-8"), timeout_s=10.0)

    def read_logs(
        self,
        udid: str,
        *,
        last: str = "30s",
        limit: int = 100,
        predicate: str | None = None,
        timeout_s: float = 15.0,
    ) -> dict[str, Any]:
        if not is_valid_udid(udid):
            raise SimulatorError("request.invalid_payload", "Invalid simulator UDID.", http_status=400)
        clean_last, clean_limit, clean_pred = validate_log_query(last=last, limit=limit, predicate=predicate)
        args = ["spawn", udid, "log", "show", "--style", "compact", "--last", clean_last]
        if clean_pred:
            args.extend(["--predicate", clean_pred])
        proc = self._run_simctl(args, timeout_s=timeout_s)
        raw = proc.stdout[:_MAX_LOG_BYTES]
        truncated_bytes = len(proc.stdout) > _MAX_LOG_BYTES
        lines = raw.decode("utf-8", errors="replace").splitlines()
        truncated_lines = len(lines) > clean_limit
        if truncated_lines:
            lines = lines[-clean_limit:]
        return {
            "ok": True,
            "udid": udid,
            "last": clean_last,
            "limit": clean_limit,
            "predicate": clean_pred,
            "count": len(lines),
            "truncated": bool(truncated_bytes or truncated_lines),
            "lines": lines,
        }
