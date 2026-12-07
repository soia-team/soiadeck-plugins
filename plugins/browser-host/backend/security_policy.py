"""SSRF, DNS-rebinding, redirect, download, upload, and cert security policy."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import ipaddress
import os
from pathlib import Path, PurePosixPath
import socket
from urllib.parse import urljoin, urlsplit

from .errors import BrowserEngineError

MAX_URL_LENGTH = 8192

PROTECTED_PORTS = frozenset({5173, 9333, 21005, 21010, 21011, 21998, 21999})

ALLOWED_NAVIGATION_SCHEMES = frozenset({"http", "https"})
ALLOWED_WEBSOCKET_SCHEMES = frozenset({"ws", "wss"})
BLOCKED_SCHEMES = frozenset(
    {"file", "javascript", "chrome", "chrome-extension", "devtools", "data", "blob", "ftp", "vbscript"}
)

BLOCKED_HOSTNAMES = frozenset({"localhost", "ip6-localhost", "ip6-loopback", "metadata.google.internal"})
BLOCKED_DOMAIN_SUFFIXES = (".localhost", ".internal", ".local", ".lan", ".home.arpa")
TUN_FAKE_IP_NET = ipaddress.ip_network("198.18.0.0/15")

BLOCKED_IPV4_NETS = (
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("192.0.2.0/24"),
    ipaddress.ip_network("192.88.99.0/24"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
    ipaddress.ip_network("224.0.0.0/4"),
    ipaddress.ip_network("240.0.0.0/4"),
    ipaddress.ip_network("255.255.255.255/32"),
)

BLOCKED_IPV6_NETS = (
    ipaddress.ip_network("::/128"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("::ffff:0:0/96"),
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("100::/64"),
    ipaddress.ip_network("2001:2::/48"),
    ipaddress.ip_network("2001:db8::/32"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
)

DOWNLOAD_BLOCKED_EXTENSIONS = frozenset(
    {
        ".exe",
        ".msi",
        ".bat",
        ".cmd",
        ".com",
        ".ps1",
        ".vbs",
        ".js",
        ".jse",
        ".wsf",
        ".wsh",
        ".scr",
        ".sh",
        ".bash",
        ".zsh",
        ".command",
        ".dmg",
        ".pkg",
        ".app",
        ".iso",
        ".img",
        ".deb",
        ".rpm",
        ".apk",
        ".jar",
        ".crx",
        ".xpi",
    }
)

HostResolver = Callable[[str, int], Sequence[str]]


def _unwrap_embedded_ipv4(ip: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """Extract embedded IPv4 addresses from v4-mapped, 6to4, Teredo, or NAT64 addresses."""
    embedded: list[ipaddress.IPv4Address] = []
    if ip.ipv4_mapped is not None:
        embedded.append(ip.ipv4_mapped)
    if ip.sixtofour is not None:
        embedded.append(ip.sixtofour)
    if ip.teredo is not None:
        embedded.extend(ip.teredo)
    nat64 = ipaddress.ip_network("64:ff9b::/96")
    nat64_local = ipaddress.ip_network("64:ff9b:1::/48")
    if ip in nat64 or ip in nat64_local:
        embedded.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return embedded


def is_tun_fake_ip_eligible_host(raw_host: str) -> bool:
    """Allow RFC 2544 TUN Fake-IP resolution only for non-literal multi-label public domains."""
    cleaned = raw_host.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if not cleaned:
        return False
    host_no_zone = cleaned.split("%", 1)[0]
    try:
        ipaddress.ip_address(host_no_zone)
    except ValueError:
        pass
    else:
        return False
    try:
        host = _normalize_ascii_host(cleaned)
    except BrowserEngineError:
        return False
    if (
        "." not in host
        or host in BLOCKED_HOSTNAMES
        or any(host.endswith(suffix) for suffix in BLOCKED_DOMAIN_SUFFIXES)
        or _try_parse_nonstandard_ipv4(host) is not None
    ):
        return False
    return True


def is_blocked_ip(raw_ip: str, *, allow_tun_fake_ip: bool = False) -> tuple[bool, str | None]:
    """Return ``(blocked, reason)`` for any literal IPv4/IPv6 string."""
    cleaned = raw_ip.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0]
    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        return True, "invalid_ip"

    if isinstance(ip_obj, ipaddress.IPv4Address):
        if allow_tun_fake_ip and ip_obj in TUN_FAKE_IP_NET:
            return False, None
        if any(ip_obj in net for net in BLOCKED_IPV4_NETS) or (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            return True, "internal_origin"
        return False, None

    if any(ip_obj in net for net in BLOCKED_IPV6_NETS) or (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    ):
        return True, "internal_origin"
    for v4 in _unwrap_embedded_ipv4(ip_obj):
        blocked, reason = is_blocked_ip(str(v4))
        if blocked:
            return True, reason or "internal_origin"
    return False, None


def default_host_resolver(host: str, port: int) -> list[str]:
    """Resolve all unique IPv4/IPv6 addresses for ``host`` via standard ``socket.getaddrinfo``."""
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if isinstance(sockaddr, tuple) and sockaddr:
            addr = str(sockaddr[0])
            if addr not in ips:
                ips.append(addr)
    return ips


def _default_port_for_scheme(scheme: str) -> int:
    if scheme in ("https", "wss"):
        return 443
    return 80


def _try_parse_nonstandard_ipv4(host: str) -> str | None:
    """Catch shorthand, decimal, hex, and octal IPv4 forms before DNS."""
    if not host or any(c for c in host if c not in "0123456789abcdefABCDEFxX."):
        return None
    try:
        packed = socket.inet_aton(host)
    except OSError:
        return None
    return socket.inet_ntoa(packed)


def _normalize_ascii_host(hostname: str) -> str:
    stripped = hostname.strip().rstrip(".")
    if not stripped:
        raise BrowserEngineError("url_invalid", "URL hostname is empty.")
    try:
        return stripped.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise BrowserEngineError("url_invalid", "Invalid IDNA hostname.") from exc


class UrlSecurityPolicy:
    """Enforces scheme, host, IPv4/IPv6, port, redirect, and DNS-rebinding guards."""

    def __init__(
        self,
        *,
        protected_ports: Sequence[int] = (),
        resolver: HostResolver | None = None,
    ) -> None:
        self._protected_ports = PROTECTED_PORTS.union(int(p) for p in protected_ports if int(p) > 0)
        self._resolver = resolver or default_host_resolver

    def check_port(self, port: int) -> None:
        """Reject invalid or protected host/daemon ports."""
        if not 1 <= port <= 65535:
            raise BrowserEngineError("url_invalid", "URL port out of range.")
        if port in self._protected_ports:
            raise BrowserEngineError(
                "url_blocked",
                "Target port is protected and forbidden.",
                details={"reason": "protected_port", "port": port},
            )

    def validate_url_target(
        self,
        raw_url: str,
        *,
        resource_type: str = "Document",
        method: str = "GET",
    ) -> tuple[str, int, list[str]]:
        """Validate scheme, format, ports, literal IPs, and every DNS-resolved IP."""
        if not isinstance(raw_url, str) or not raw_url.strip():
            raise BrowserEngineError("url_invalid", "Empty URL.")
        if len(raw_url) > MAX_URL_LENGTH:
            raise BrowserEngineError(
                "url_blocked",
                "URL exceeds maximum allowed length.",
                details={"reason": "too_long"},
            )
        if raw_url == "about:blank" and resource_type in ("Document", "SubFrame"):
            return "about:blank", 0, []

        parsed = urlsplit(raw_url)
        scheme = parsed.scheme.lower()
        allowed_schemes = set(ALLOWED_NAVIGATION_SCHEMES)
        if resource_type.lower() == "websocket":
            allowed_schemes.update(ALLOWED_WEBSOCKET_SCHEMES)
        if scheme in BLOCKED_SCHEMES or scheme not in allowed_schemes:
            raise BrowserEngineError(
                "url_blocked" if scheme in BLOCKED_SCHEMES else "url_invalid",
                f"Blocked URL scheme '{scheme}'.",
                details={"reason": "blocked_scheme", "scheme": scheme},
            )
        if parsed.username is not None or parsed.password is not None:
            raise BrowserEngineError(
                "url_blocked",
                "Credentials inside URL authority are forbidden.",
                details={"reason": "userinfo"},
            )
        if parsed.hostname is None:
            raise BrowserEngineError("url_invalid", "URL missing hostname.")
        try:
            explicit_port = parsed.port
        except ValueError as exc:
            raise BrowserEngineError("url_invalid", "URL contains invalid port.") from exc
        port = explicit_port if explicit_port is not None else _default_port_for_scheme(scheme)
        return self.validate_authority(parsed.hostname, port, method=method)

    def validate_authority(
        self,
        raw_host: str,
        port: int,
        *,
        method: str = "GET",
    ) -> tuple[str, int, list[str]]:
        """Validate a host/port target, resolving DNS once and checking every IP."""
        self.check_port(port)
        cleaned = raw_host.strip()
        if cleaned.startswith("[") and cleaned.endswith("]"):
            cleaned = cleaned[1:-1]
        if not cleaned:
            raise BrowserEngineError("url_invalid", "URL missing hostname.")
        host_no_zone = cleaned.split("%", 1)[0]
        try:
            ipaddress.ip_address(host_no_zone)
        except ValueError:
            pass
        else:
            blocked, reason = is_blocked_ip(cleaned)
            if blocked:
                raise BrowserEngineError(
                    "url_blocked",
                    "Target IP literal is blocked.",
                    details={"reason": reason or "internal_origin", "method": method.upper()},
                )
            return host_no_zone, port, [host_no_zone]

        host = _normalize_ascii_host(cleaned)
        if host in BLOCKED_HOSTNAMES or any(host.endswith(suffix) for suffix in BLOCKED_DOMAIN_SUFFIXES):
            raise BrowserEngineError(
                "url_blocked",
                "Target hostname resolves to a restricted local/internal domain.",
                details={"reason": "internal_origin", "host": host, "method": method.upper()},
            )

        literal_ip = _try_parse_nonstandard_ipv4(host)
        if literal_ip is not None:
            blocked, reason = is_blocked_ip(literal_ip)
            if blocked:
                raise BrowserEngineError(
                    "url_blocked",
                    "Target numeric IP is blocked.",
                    details={"reason": reason or "internal_origin", "method": method.upper()},
                )
            return host, port, [literal_ip]

        try:
            resolved = list(self._resolver(host, port))
        except OSError as exc:
            raise BrowserEngineError(
                "navigation_failed",
                f"DNS resolution failed: {type(exc).__name__}.",
                retryable=True,
                details={"reason": "dns_resolution_failed", "host": host},
            ) from exc

        if not resolved:
            raise BrowserEngineError(
                "navigation_failed",
                "DNS resolution returned no addresses.",
                retryable=True,
                details={"reason": "dns_empty", "host": host},
            )
        allow_fake_ip = is_tun_fake_ip_eligible_host(host)
        for addr in resolved:
            blocked, reason = is_blocked_ip(addr, allow_tun_fake_ip=allow_fake_ip)
            if blocked:
                raise BrowserEngineError(
                    "url_blocked",
                    "Resolved IP address falls within a restricted range.",
                    details={"reason": reason or "internal_origin", "host": host, "method": method.upper()},
                )
        return host, port, resolved

    def check_redirect_hop(
        self,
        current_url: str,
        location_header: str,
        *,
        resource_type: str = "Document",
        method: str = "GET",
    ) -> tuple[str, int, list[str]]:
        """Resolve a 3xx ``Location`` header relative to ``current_url`` and validate it."""
        if not isinstance(location_header, str) or not location_header.strip():
            raise BrowserEngineError("url_invalid", "Redirect response missing Location header.")
        next_url = urljoin(current_url, location_header.strip())
        return self.validate_url_target(next_url, resource_type=resource_type, method=method)

    def check_remote_endpoint(self, remote_ip: str | None, remote_port: int | None = None) -> None:
        """Re-check the post-connect TCP peer IP/port against DNS rebinding (TOCTOU)."""
        if remote_port is not None and int(remote_port) > 0:
            self.check_port(int(remote_port))
        if not isinstance(remote_ip, str) or not remote_ip.strip():
            return
        blocked, reason = is_blocked_ip(remote_ip)
        if blocked:
            raise BrowserEngineError(
                "url_blocked",
                "Connected peer IP violated policy (DNS rebinding blocked).",
                details={"reason": reason or "dns_rebinding_blocked"},
            )


def sanitize_download_filename(raw_name: str, *, mode: str = "agent") -> str:
    """Validate extension policy and strip traversal/directory components from download names."""
    cleaned = os.path.basename(raw_name.replace("\\", "/").strip())
    if not cleaned or cleaned in {".", ".."}:
        cleaned = "download.bin"
    suffixes = [ext.lower() for ext in PurePosixPath(cleaned).suffixes]
    if mode == "agent" and any(ext in DOWNLOAD_BLOCKED_EXTENSIONS for ext in suffixes):
        blocked_ext = next(ext for ext in reversed(suffixes) if ext in DOWNLOAD_BLOCKED_EXTENSIONS)
        raise BrowserEngineError(
            "download_denied",
            f"Executable download blocked in agent mode ({blocked_ext}).",
            details={"ext": blocked_ext},
        )
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in cleaned)
    return safe[:120] or "download.bin"


def ensure_isolated_download_dir(data_root: Path, session_id: str) -> Path:
    """Create a 0700 per-session download staging directory inside ``data_root``."""
    safe_sid = "".join(ch for ch in session_id if ch.isalnum() or ch in "-_")
    if not safe_sid:
        raise BrowserEngineError("internal_error", "Invalid session identifier.")
    target = (data_root / "downloads" / safe_sid).resolve()
    base = (data_root / "downloads").resolve()
    if not target.is_relative_to(base):
        raise BrowserEngineError("internal_error", "Download directory escapes data root.")
    base.mkdir(parents=True, exist_ok=True)
    os.chmod(base, 0o700)
    target.mkdir(parents=True, exist_ok=True)
    os.chmod(target, 0o700)
    return target
