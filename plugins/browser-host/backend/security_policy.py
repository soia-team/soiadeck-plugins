"""SSRF, DNS-rebinding, redirect, download, upload, and cert security policy."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
import ipaddress
import os
from pathlib import Path, PurePosixPath
import shutil
import socket
import threading
import time
from urllib.parse import urljoin, urlsplit

from .errors import BrowserEngineError

MAX_URL_LENGTH = 8192

PROTECTED_PORTS = frozenset({5173, 9333, 21005, 21010, 21011, 21998, 21999})

ALLOWED_NAVIGATION_SCHEMES = frozenset({"http", "https"})
ALLOWED_WEBSOCKET_SCHEMES = frozenset({"ws", "wss"})
ALLOWED_EXEMPT_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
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


def is_strict_loopback_ip(raw_ip: str) -> bool:
    """Return True only when ``raw_ip`` is an unmasked IPv4/IPv6 loopback literal (127.0.0.0/8 or ::1)."""
    cleaned = raw_ip.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    if not cleaned or "%" in cleaned or "::ffff:" in cleaned.lower():
        return False
    try:
        ip_obj = ipaddress.ip_address(cleaned)
    except ValueError:
        return False
    if isinstance(ip_obj, ipaddress.IPv4Address):
        return ip_obj.is_loopback
    return ip_obj == ipaddress.IPv6Address("::1")


def _canonicalize_loopback_host_token(raw_host: str) -> str | None:
    cleaned = raw_host.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    cleaned = cleaned.rstrip(".").lower()
    if not cleaned or "%" in cleaned or "::ffff:" in cleaned:
        return None
    if cleaned == "127.0.0.1":
        return "127.0.0.1"
    if cleaned == "localhost":
        return "localhost"
    if ":" in cleaned:
        try:
            ip_obj = ipaddress.ip_address(cleaned)
        except ValueError:
            return None
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj == ipaddress.IPv6Address("::1"):
            return "::1"
    return None


def _format_origin(scheme: str, host: str, port: int) -> str:
    host_wire = f"[{host}]" if ":" in host else host
    return f"{scheme}://{host_wire}:{port}"


def canonicalize_loopback_target(
    raw_url: str | None = None,
    *,
    host: str | None = None,
    port: int | None = None,
) -> tuple[str, int, str]:
    """Validate and canonicalize an HTTP loopback single-port exemption target."""
    resolved_host: str | None = None
    resolved_port: int | None = None

    if raw_url is not None:
        if not isinstance(raw_url, str) or not raw_url.strip():
            raise BrowserEngineError("url_invalid", "Exemption URL must be a non-empty string.")
        if len(raw_url) > MAX_URL_LENGTH:
            raise BrowserEngineError(
                "url_blocked",
                "URL exceeds maximum allowed length.",
                details={"reason": "too_long", "exemptable": False},
            )
        try:
            parsed = urlsplit(raw_url.strip())
        except ValueError as exc:
            raise BrowserEngineError("url_invalid", "Invalid exemption URL.") from exc
        if parsed.scheme.lower() != "http":
            raise BrowserEngineError(
                "url_blocked",
                "Only plain http:// loopback targets can be exempted.",
                details={"reason": "exemption_scheme_forbidden", "exemptable": False},
            )
        if parsed.username is not None or parsed.password is not None:
            raise BrowserEngineError(
                "url_blocked",
                "Credentials inside URL authority are forbidden.",
                details={"reason": "userinfo", "exemptable": False},
            )
        if not parsed.hostname:
            raise BrowserEngineError("url_invalid", "Exemption URL is missing hostname.")
        try:
            explicit_port = parsed.port
        except ValueError as exc:
            raise BrowserEngineError("url_invalid", "Exemption URL contains invalid port.") from exc
        resolved_port = explicit_port if explicit_port is not None else 80
        resolved_host = _canonicalize_loopback_host_token(parsed.hostname)
        if resolved_host is None:
            raise BrowserEngineError(
                "url_blocked",
                "Target host is ineligible for localhost exemption.",
                details={"reason": "exemption_target_forbidden", "exemptable": False},
            )

    if host is not None:
        if not isinstance(host, str) or not host.strip():
            raise BrowserEngineError("url_invalid", "Host must be a non-empty string.")
        canon_h = _canonicalize_loopback_host_token(host)
        if canon_h is None:
            raise BrowserEngineError(
                "url_blocked",
                "Target host is ineligible for localhost exemption.",
                details={"reason": "exemption_target_forbidden", "exemptable": False},
            )
        if resolved_host is not None and resolved_host != canon_h:
            raise BrowserEngineError("url_invalid", "URL host does not match target host.")
        resolved_host = canon_h

    if port is not None:
        if isinstance(port, bool) or not isinstance(port, int):
            raise BrowserEngineError("url_invalid", "Port must be an integer.")
        if not 1 <= port <= 65535:
            raise BrowserEngineError("url_invalid", "Port out of range (1..65535).")
        if resolved_port is not None and resolved_port != port:
            raise BrowserEngineError("url_invalid", "URL port does not match target port.")
        resolved_port = port

    if resolved_host is None or resolved_port is None:
        raise BrowserEngineError("url_invalid", "Exemption target requires URL or host/port.")
    if not 1 <= resolved_port <= 65535:
        raise BrowserEngineError("url_invalid", "Port out of range (1..65535).")
    return resolved_host, resolved_port, _format_origin("http", resolved_host, resolved_port)


def _extract_http_origin_tuple(raw_url: str | None) -> tuple[str, str, int] | None:
    """Return ``(scheme, normalized_host, port)`` or ``None`` if absent; ``("", "", 0)`` if malformed."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        return None
    cleaned = raw_url.strip()
    if cleaned == "about:blank":
        return None
    try:
        parsed = urlsplit(cleaned)
    except ValueError:
        return ("", "", 0)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https", "ws", "wss") or not parsed.hostname:
        return ("", "", 0)
    try:
        explicit_port = parsed.port
    except ValueError:
        return ("", "", 0)
    port = explicit_port if explicit_port is not None else _default_port_for_scheme(scheme)
    canon_loopback = _canonicalize_loopback_host_token(parsed.hostname)
    if canon_loopback is not None:
        return (scheme, canon_loopback, port)
    try:
        ascii_host = _normalize_ascii_host(parsed.hostname)
    except BrowserEngineError:
        return ("", "", 0)
    return (scheme, ascii_host, port)


def _norm_host_key(raw_host: str) -> str:
    cleaned = raw_host.strip()
    if cleaned.startswith("[") and cleaned.endswith("]"):
        cleaned = cleaned[1:-1]
    canon = _canonicalize_loopback_host_token(cleaned)
    if canon is not None:
        return canon
    return cleaned.split("%", 1)[0].rstrip(".").lower()


class UrlSecurityPolicy:
    """Enforces scheme, host, IPv4/IPv6, port, redirect, DNS-rebinding, and narrow loopback guards."""

    def __init__(
        self,
        *,
        protected_ports: Sequence[int] = (),
        resolver: HostResolver | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._protected_ports = set(PROTECTED_PORTS).union(int(p) for p in protected_ports if int(p) > 0)
        self._resolver = resolver or default_host_resolver
        self._exemptions: dict[str, set[tuple[str, int]]] = {}

    @property
    def protected_ports(self) -> frozenset[int]:
        with self._lock:
            return frozenset(self._protected_ports)

    def add_protected_ports(self, ports: Sequence[int]) -> None:
        """Append dynamic host/plugin ports to the immutable blocklist."""
        valid = [
            int(p)
            for p in ports
            if isinstance(p, int) and not isinstance(p, bool) and 1 <= int(p) <= 65535
        ]
        if not valid:
            return
        with self._lock:
            self._protected_ports.update(valid)

    def check_port(self, port: int) -> None:
        """Reject invalid or protected host/daemon ports."""
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise BrowserEngineError("url_invalid", "URL port out of range.")
        with self._lock:
            is_protected = port in self._protected_ports
        if is_protected:
            raise BrowserEngineError(
                "url_blocked",
                "Target port is protected and forbidden.",
                details={"reason": "protected_port", "port": port, "exemptable": False},
            )

    def is_exemptable_target(
        self,
        raw_url: str | None = None,
        *,
        host: str | None = None,
        port: int | None = None,
        extra_protected_ports: Sequence[int] = (),
    ) -> bool:
        """Return True iff target is a valid non-protected exact HTTP loopback origin."""
        try:
            _chost, cport, _origin = canonicalize_loopback_target(raw_url, host=host, port=port)
        except BrowserEngineError:
            return False
        extra = {
            int(p)
            for p in extra_protected_ports
            if isinstance(p, int) and not isinstance(p, bool) and 1 <= int(p) <= 65535
        }
        with self._lock:
            return cport not in self._protected_ports and cport not in extra

    def grant_localhost_exemption(
        self,
        session_id: str,
        *,
        raw_url: str | None = None,
        host: str | None = None,
        port: int | None = None,
        extra_protected_ports: Sequence[int] = (),
    ) -> tuple[str, int, str]:
        """Grant an in-memory ``(session_id, loopback_host, exact_port)`` exemption after safety checks."""
        clean_sid = session_id.strip() if isinstance(session_id, str) else ""
        if not clean_sid:
            raise BrowserEngineError("url_invalid", "Exemption requires a valid session_id.")
        self.add_protected_ports(extra_protected_ports)
        canon_host, resolved_port, origin = canonicalize_loopback_target(raw_url, host=host, port=port)
        self.check_port(resolved_port)
        if canon_host == "localhost":
            try:
                resolved_ips = list(self._resolver("localhost", resolved_port))
            except OSError as exc:
                raise BrowserEngineError(
                    "url_blocked",
                    "Loopback hostname failed DNS verification.",
                    details={"reason": "internal_origin", "exemptable": False},
                ) from exc
            if not resolved_ips or not all(is_strict_loopback_ip(ip) for ip in resolved_ips):
                raise BrowserEngineError(
                    "url_blocked",
                    "Loopback hostname resolved outside local loopback range.",
                    details={"reason": "internal_origin", "exemptable": False},
                )
        with self._lock:
            self._exemptions.setdefault(clean_sid, set()).add((canon_host, resolved_port))
        return canon_host, resolved_port, origin

    def revoke_localhost_exemption(
        self,
        session_id: str,
        *,
        raw_url: str | None = None,
        host: str | None = None,
        port: int | None = None,
    ) -> bool:
        """Revoke one single-port exemption for ``session_id``."""
        clean_sid = session_id.strip() if isinstance(session_id, str) else ""
        if not clean_sid:
            return False
        canon_host, resolved_port, _origin = canonicalize_loopback_target(raw_url, host=host, port=port)
        with self._lock:
            entries = self._exemptions.get(clean_sid)
            if not entries or (canon_host, resolved_port) not in entries:
                return False
            entries.discard((canon_host, resolved_port))
            if not entries:
                self._exemptions.pop(clean_sid, None)
        return True

    def revoke_session_exemptions(self, session_id: str) -> int:
        """Revoke every localhost exemption bound to ``session_id``."""
        clean_sid = session_id.strip() if isinstance(session_id, str) else ""
        if not clean_sid:
            return 0
        with self._lock:
            entries = self._exemptions.pop(clean_sid, None)
            return len(entries) if entries else 0

    def list_session_exemptions(self, session_id: str) -> list[tuple[str, int]]:
        clean_sid = session_id.strip() if isinstance(session_id, str) else ""
        if not clean_sid:
            return []
        with self._lock:
            return sorted(self._exemptions.get(clean_sid, ()))

    def is_session_exempted(self, session_id: str | None, host: str, port: int) -> bool:
        clean_sid = session_id.strip() if isinstance(session_id, str) else ""
        if not clean_sid:
            return False
        canon = _canonicalize_loopback_host_token(host)
        if canon is None:
            return False
        with self._lock:
            if port in self._protected_ports:
                return False
            return (canon, port) in self._exemptions.get(clean_sid, ())

    def has_any_active_exemption(self, host: str, port: int) -> bool:
        canon = _canonicalize_loopback_host_token(host)
        if canon is None:
            return False
        with self._lock:
            if port in self._protected_ports:
                return False
            return any((canon, port) in entries for entries in self._exemptions.values())

    def _is_exemption_active(
        self,
        *,
        host: str,
        port: int,
        session_id: str | None,
        use_active_exemptions: bool,
    ) -> bool:
        if session_id is not None:
            return self.is_session_exempted(session_id, host, port)
        if use_active_exemptions:
            return self.has_any_active_exemption(host, port)
        return False

    def _enforce_same_origin_exemption_context(
        self,
        *,
        target_host: str,
        target_port: int,
        resource_type: str,
        top_level_url: str | None,
        referer_url: str | None,
        origin_url: str | None,
        require_same_top_origin: bool = False,
    ) -> None:
        expected = ("http", target_host, target_port)
        if resource_type != "Document" or require_same_top_origin:
            top_origin = _extract_http_origin_tuple(top_level_url) if top_level_url is not None else None
            if top_origin is not None and top_origin != expected:
                reason = (
                    "cross_origin_navigation_to_loopback"
                    if resource_type == "Document"
                    else "cross_origin_subresource_to_loopback"
                )
                raise BrowserEngineError(
                    "url_blocked",
                    "Cross-origin access from non-exempt top-level document to localhost is forbidden.",
                    details={"reason": reason, "exemptable": False},
                )
        for ctx_label, ctx_url in (("referer", referer_url), ("origin", origin_url)):
            parsed_ctx = _extract_http_origin_tuple(ctx_url)
            if parsed_ctx is not None and (parsed_ctx[1], parsed_ctx[2]) != (target_host, target_port):
                raise BrowserEngineError(
                    "url_blocked",
                    "Cross-origin access to an exempted localhost port is forbidden.",
                    details={"reason": f"cross_origin_{ctx_label}_to_loopback", "exemptable": False},
                )

    def _blocked_error(
        self,
        message: str,
        *,
        raw_url: str | None = None,
        reason: str = "internal_origin",
        host: str | None = None,
        method: str = "GET",
    ) -> BrowserEngineError:
        exemptable = bool(raw_url and self.is_exemptable_target(raw_url))
        details: dict[str, object] = {
            "reason": reason,
            "method": method.upper(),
            "exemptable": exemptable,
        }
        if host is not None:
            details["host"] = host
        if raw_url is not None:
            details["url"] = raw_url
        return BrowserEngineError("url_blocked", message, details=details)

    def validate_url_target(
        self,
        raw_url: str,
        *,
        resource_type: str = "Document",
        method: str = "GET",
        session_id: str | None = None,
        use_active_exemptions: bool = False,
        top_level_url: str | None = None,
        referer_url: str | None = None,
        origin_url: str | None = None,
        require_same_top_origin: bool = False,
    ) -> tuple[str, int, list[str]]:
        """Validate scheme, format, ports, literal IPs, DNS-resolved IPs, and narrow exemptions."""
        if not isinstance(raw_url, str) or not raw_url.strip():
            raise BrowserEngineError("url_invalid", "Empty URL.")
        if len(raw_url) > MAX_URL_LENGTH:
            raise BrowserEngineError(
                "url_blocked",
                "URL exceeds maximum allowed length.",
                details={"reason": "too_long", "exemptable": False},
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
                details={"reason": "blocked_scheme", "scheme": scheme, "exemptable": False},
            )
        if parsed.username is not None or parsed.password is not None:
            raise BrowserEngineError(
                "url_blocked",
                "Credentials inside URL authority are forbidden.",
                details={"reason": "userinfo", "exemptable": False},
            )
        if parsed.hostname is None:
            raise BrowserEngineError("url_invalid", "URL missing hostname.")
        try:
            explicit_port = parsed.port
        except ValueError as exc:
            raise BrowserEngineError("url_invalid", "URL contains invalid port.") from exc
        port = explicit_port if explicit_port is not None else _default_port_for_scheme(scheme)
        return self.validate_authority(
            parsed.hostname,
            port,
            method=method,
            scheme=scheme,
            resource_type=resource_type,
            raw_url=raw_url,
            session_id=session_id,
            use_active_exemptions=use_active_exemptions,
            top_level_url=top_level_url,
            referer_url=referer_url,
            origin_url=origin_url,
            require_same_top_origin=require_same_top_origin,
        )

    def validate_authority(
        self,
        raw_host: str,
        port: int,
        *,
        method: str = "GET",
        scheme: str = "http",
        resource_type: str = "Document",
        raw_url: str | None = None,
        session_id: str | None = None,
        use_active_exemptions: bool = False,
        top_level_url: str | None = None,
        referer_url: str | None = None,
        origin_url: str | None = None,
        require_same_top_origin: bool = False,
    ) -> tuple[str, int, list[str]]:
        """Validate a host/port target, resolving DNS once and checking every IP."""
        self.check_port(port)
        cleaned = raw_host.strip()
        if cleaned.startswith("[") and cleaned.endswith("]"):
            cleaned = cleaned[1:-1]
        if not cleaned:
            raise BrowserEngineError("url_invalid", "URL missing hostname.")
        host_no_zone = cleaned.split("%", 1)[0]
        canon_loopback = _canonicalize_loopback_host_token(cleaned)
        scheme_allows_exemption = scheme == "http" or (scheme == "ws" and resource_type.lower() == "websocket")
        exempt_active = (
            canon_loopback is not None
            and scheme_allows_exemption
            and self._is_exemption_active(
                host=canon_loopback,
                port=port,
                session_id=session_id,
                use_active_exemptions=use_active_exemptions,
            )
        )

        try:
            ipaddress.ip_address(host_no_zone)
        except ValueError:
            pass
        else:
            if exempt_active and is_strict_loopback_ip(host_no_zone):
                self._enforce_same_origin_exemption_context(
                    target_host=canon_loopback,  # type: ignore[arg-type]
                    target_port=port,
                    resource_type=resource_type,
                    top_level_url=top_level_url,
                    referer_url=referer_url,
                    origin_url=origin_url,
                    require_same_top_origin=require_same_top_origin,
                )
                return canon_loopback, port, [canon_loopback]  # type: ignore[return-value]
            blocked, reason = is_blocked_ip(cleaned)
            if blocked:
                raise self._blocked_error(
                    "Target IP literal is blocked.",
                    raw_url=raw_url,
                    reason=reason or "internal_origin",
                    method=method,
                )
            return host_no_zone, port, [host_no_zone]

        host = _normalize_ascii_host(cleaned)
        if host in BLOCKED_HOSTNAMES or any(host.endswith(suffix) for suffix in BLOCKED_DOMAIN_SUFFIXES):
            if exempt_active and canon_loopback == "localhost":
                self._enforce_same_origin_exemption_context(
                    target_host="localhost",
                    target_port=port,
                    resource_type=resource_type,
                    top_level_url=top_level_url,
                    referer_url=referer_url,
                    origin_url=origin_url,
                    require_same_top_origin=require_same_top_origin,
                )
                try:
                    resolved_local = list(self._resolver("localhost", port))
                except OSError as exc:
                    raise BrowserEngineError(
                        "navigation_failed",
                        f"DNS resolution failed: {type(exc).__name__}.",
                        retryable=True,
                        details={"reason": "dns_resolution_failed", "host": host},
                    ) from exc
                if not resolved_local or not all(is_strict_loopback_ip(addr) for addr in resolved_local):
                    raise self._blocked_error(
                        "Loopback hostname resolved outside local loopback range.",
                        raw_url=raw_url,
                        reason="internal_origin",
                        host=host,
                        method=method,
                    )
                return "localhost", port, resolved_local
            raise self._blocked_error(
                "Target hostname resolves to a restricted local/internal domain.",
                raw_url=raw_url,
                reason="internal_origin",
                host=host,
                method=method,
            )

        literal_ip = _try_parse_nonstandard_ipv4(host)
        if literal_ip is not None:
            blocked, reason = is_blocked_ip(literal_ip)
            if blocked:
                raise self._blocked_error(
                    "Target numeric IP is blocked.",
                    raw_url=raw_url,
                    reason=reason or "internal_origin",
                    method=method,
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
                raise self._blocked_error(
                    "Resolved IP address falls within a restricted range.",
                    raw_url=raw_url,
                    reason=reason or "internal_origin",
                    host=host,
                    method=method,
                )
        return host, port, resolved

    def check_redirect_hop(
        self,
        current_url: str,
        location_header: str,
        *,
        resource_type: str = "Document",
        method: str = "GET",
        session_id: str | None = None,
        use_active_exemptions: bool = False,
        top_level_url: str | None = None,
    ) -> tuple[str, int, list[str]]:
        """Resolve a 3xx ``Location`` header relative to ``current_url`` and validate it."""
        if not isinstance(location_header, str) or not location_header.strip():
            raise BrowserEngineError("url_invalid", "Redirect response missing Location header.")
        next_url = urljoin(current_url, location_header.strip())
        cur_origin = _extract_http_origin_tuple(current_url)
        next_origin = _extract_http_origin_tuple(next_url)
        if next_origin is not None and _canonicalize_loopback_host_token(next_origin[1]) is not None:
            if cur_origin is None or (cur_origin[0], cur_origin[1], cur_origin[2]) != (
                "http",
                next_origin[1],
                next_origin[2],
            ):
                raise BrowserEngineError(
                    "url_blocked",
                    "Cross-origin redirect to localhost is forbidden.",
                    details={
                        "reason": "cross_origin_redirect_to_loopback",
                        "method": method.upper(),
                        "exemptable": False,
                    },
                )
        return self.validate_url_target(
            next_url,
            resource_type=resource_type,
            method=method,
            session_id=session_id,
            use_active_exemptions=use_active_exemptions,
            top_level_url=top_level_url or current_url,
            referer_url=current_url,
        )

    def check_remote_endpoint(
        self,
        remote_ip: str | None,
        remote_port: int | None = None,
        *,
        session_id: str | None = None,
        top_level_url: str | None = None,
    ) -> None:
        """Re-check the post-connect TCP peer IP/port against DNS rebinding (TOCTOU)."""
        if remote_port is not None and int(remote_port) > 0:
            self.check_port(int(remote_port))
        if not isinstance(remote_ip, str) or not remote_ip.strip():
            return
        if (
            session_id is not None
            and remote_port is not None
            and int(remote_port) > 0
            and is_strict_loopback_ip(remote_ip)
        ):
            top_origin = _extract_http_origin_tuple(top_level_url)
            if (
                top_origin is not None
                and top_origin[0] == "http"
                and top_origin[2] == int(remote_port)
                and self.is_session_exempted(session_id, top_origin[1], int(remote_port))
            ):
                return
        blocked, reason = is_blocked_ip(remote_ip)
        if blocked:
            raise BrowserEngineError(
                "url_blocked",
                "Connected peer IP violated policy (DNS rebinding blocked).",
                details={"reason": reason or "dns_rebinding_blocked", "exemptable": False},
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


DOWNLOAD_MAX_AGE_S = 24 * 60 * 60
DOWNLOAD_MAX_TOTAL_BYTES = 1024 * 1024 * 1024


def _safe_download_session_id(session_id: str) -> str:
    return "".join(ch for ch in session_id if ch.isalnum() or ch in "-_")


def ensure_isolated_download_dir(data_root: Path, session_id: str) -> Path:
    """Create a 0700 per-session download staging directory inside ``data_root``."""
    safe_sid = _safe_download_session_id(session_id)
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


def cleanup_session_download_dir(data_root: Path, session_id: str) -> bool:
    """Remove a closed session's isolated download directory inside ``data_root``."""
    safe_sid = _safe_download_session_id(session_id)
    if not safe_sid:
        return False
    base = (data_root / "downloads").resolve()
    candidate = base / safe_sid
    if candidate.is_symlink():
        try:
            candidate.unlink()
            return True
        except OSError:
            return False
    if not candidate.exists():
        return False
    resolved = candidate.resolve()
    if not resolved.is_relative_to(base) or resolved == base:
        return False
    shutil.rmtree(resolved, ignore_errors=True)
    return True


def _entry_size_and_mtime(entry: Path) -> tuple[int, float]:
    """Return total byte size and newest mtime for a file or directory tree."""
    try:
        st = entry.lstat()
    except OSError:
        return 0, 0.0
    if entry.is_symlink():
        return 0, st.st_mtime
    if not entry.is_dir():
        return st.st_size, st.st_mtime
    total = 0
    newest = st.st_mtime
    for root, _dirs, files in os.walk(entry, followlinks=False):
        root_path = Path(root)
        try:
            root_st = root_path.lstat()
            if root_st.st_mtime > newest:
                newest = root_st.st_mtime
        except OSError:
            pass
        for name in files:
            fp = root_path / name
            try:
                fst = fp.lstat()
            except OSError:
                continue
            if not fp.is_symlink():
                total += fst.st_size
            if fst.st_mtime > newest:
                newest = fst.st_mtime
    return total, newest


def reconcile_download_dirs(
    data_root: Path,
    *,
    active_session_ids: Iterable[str] = (),
    max_age_s: float = DOWNLOAD_MAX_AGE_S,
    max_total_bytes: int = DOWNLOAD_MAX_TOTAL_BYTES,
    now: float | None = None,
) -> dict[str, int]:
    """Enforce TTL and total byte cap on ``data_root/downloads/<sid>/``."""
    base = data_root / "downloads"
    if not base.exists() or base.is_symlink() or not base.is_dir():
        return {"removed_entries": 0, "reclaimed_bytes": 0, "remaining_bytes": 0}
    resolved_base = base.resolve()
    active_sids = {_safe_download_session_id(sid) for sid in active_session_ids if sid}
    now_ts = time.time() if now is None else float(now)
    removed = 0
    reclaimed = 0
    retained: list[tuple[bool, float, int, Path]] = []

    try:
        children = list(resolved_base.iterdir())
    except OSError:
        return {"removed_entries": 0, "reclaimed_bytes": 0, "remaining_bytes": 0}

    for child in children:
        if child.is_symlink():
            try:
                child.unlink()
                removed += 1
            except OSError:
                pass
            continue
        resolved = child.resolve()
        if not resolved.is_relative_to(resolved_base) or resolved == resolved_base:
            continue
        size_bytes, newest_mtime = _entry_size_and_mtime(resolved)
        is_active = child.name in active_sids
        age_s = max(0.0, now_ts - newest_mtime)
        if not is_active and age_s >= max_age_s:
            if resolved.is_dir():
                shutil.rmtree(resolved, ignore_errors=True)
            else:
                try:
                    resolved.unlink(missing_ok=True)
                except OSError:
                    pass
            removed += 1
            reclaimed += size_bytes
        else:
            retained.append((is_active, newest_mtime, size_bytes, resolved))

    total_bytes = sum(item[2] for item in retained)
    if total_bytes > max_total_bytes:
        # Evict inactive entries before active ones, oldest first within each group.
        retained.sort(key=lambda item: (item[0], item[1]))
        for _is_active, _mtime, size_bytes, resolved in retained:
            if total_bytes <= max_total_bytes:
                break
            if resolved.is_dir():
                shutil.rmtree(resolved, ignore_errors=True)
            else:
                try:
                    resolved.unlink(missing_ok=True)
                except OSError:
                    pass
            removed += 1
            reclaimed += size_bytes
            total_bytes = max(0, total_bytes - size_bytes)

    return {
        "removed_entries": removed,
        "reclaimed_bytes": reclaimed,
        "remaining_bytes": total_bytes,
    }
