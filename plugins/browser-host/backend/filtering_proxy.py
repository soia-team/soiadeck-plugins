"""In-process loopback filtering proxy with single DNS check, IP pinning, and auth."""

from __future__ import annotations

import base64
from collections.abc import Callable
import hmac
import ipaddress
import re
import secrets
import selectors
import socket
import threading
from typing import Any
from urllib.parse import urlsplit

from .errors import BrowserEngineError
from .security_policy import (
    UrlSecurityPolicy,
    is_blocked_ip,
    is_strict_loopback_ip,
    is_tun_fake_ip_eligible_host,
)

MAX_HEADER_BYTES = 65536
MAX_CHUNK_HEADER_BYTES = 4096
MAX_CHUNK_BYTES = 16 * 1024 * 1024
RELAY_CHUNK_BYTES = 16384
_HEX_DIGITS_RE = re.compile(rb"^[0-9A-Fa-f]+$")
DialIpFn = Callable[[str, int], socket.socket]

_RESP_400 = (
    b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
)
_RESP_403 = (
    b"HTTP/1.1 403 Forbidden\r\n"
    b"X-SoiaDeck-Blocked: 1\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
)
_RESP_407 = (
    b"HTTP/1.1 407 Proxy Authentication Required\r\n"
    b'Proxy-Authenticate: Basic realm="soiadeck-browser-proxy"\r\n'
    b"Connection: close\r\nContent-Length: 0\r\n\r\n"
)
_RESP_502 = (
    b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
)


def _dial_pinned_ip(pinned_ip: str, port: int, timeout: float = 15.0) -> socket.socket:
    """Open a TCP socket directly to a pre-validated numeric IP literal (no DNS lookup)."""
    ip_obj = ipaddress.ip_address(pinned_ip)
    family = socket.AF_INET6 if ip_obj.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((str(ip_obj), port))
    except Exception:
        sock.close()
        raise
    return sock


def _read_head_block(sock: socket.socket) -> tuple[bytes, bytes] | None:
    """Read HTTP head up to CRLFCRLF within ``MAX_HEADER_BYTES``."""
    buf = bytearray()
    while True:
        idx = buf.find(b"\r\n\r\n")
        if idx != -1:
            return bytes(buf[:idx]), bytes(buf[idx + 4 :])
        if len(buf) >= MAX_HEADER_BYTES:
            raise ValueError("header_too_large")
        chunk = sock.recv(4096)
        if not chunk:
            return None if not buf else (bytes(buf), b"")
        buf.extend(chunk)


def _parse_headers(lines: list[bytes]) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """Parse header lines preserving order while keeping lowercased lookup values."""
    ordered: list[tuple[str, str]] = []
    lower_map: dict[str, str] = {}
    for raw_line in lines:
        decoded = raw_line.decode("latin-1")
        if ":" not in decoded:
            raise ValueError("malformed_header")
        name, value = decoded.split(":", 1)
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("empty_header_name")
        clean_val = value.strip()
        ordered.append((clean_name, clean_val))
        lower_key = clean_name.lower()
        if lower_key in lower_map:
            lower_map[lower_key] = f"{lower_map[lower_key]}, {clean_val}"
        else:
            lower_map[lower_key] = clean_val
    return ordered, lower_map


def _parse_connect_authority(target: str) -> tuple[str, int]:
    """Parse ``CONNECT`` authority ``host:port`` or ``[ipv6]:port``."""
    if not target or "/" in target or "\\" in target or "@" in target:
        raise ValueError("invalid_connect_authority")
    if target.startswith("["):
        end_idx = target.find("]")
        if end_idx <= 1 or len(target) <= end_idx + 2 or target[end_idx + 1] != ":":
            raise ValueError("invalid_ipv6_connect_authority")
        host = target[1:end_idx]
        port_raw = target[end_idx + 2 :]
    else:
        if ":" not in target:
            raise ValueError("missing_connect_port")
        host, port_raw = target.rsplit(":", 1)
    if not host or not port_raw.isdigit():
        raise ValueError("invalid_connect_port")
    port = int(port_raw)
    if not 1 <= port <= 65535:
        raise ValueError("port_out_of_range")
    return host, port


def _forward_request_body(
    client_sock: socket.socket,
    upstream_sock: socket.socket,
    initial: bytes,
    headers: dict[str, str],
    *,
    header_wire: bytes = b"",
) -> None:
    """Forward fixed-length or chunked HTTP request body without DNS/header buffering bugs."""
    cl_raw = headers.get("content-length")
    if cl_raw is not None:
        if not cl_raw.strip().isdigit():
            raise ValueError("invalid_content_length")
        remaining = int(cl_raw.strip())
        first_body = initial[:remaining] if initial else b""
        remaining -= len(first_body)
        if header_wire or first_body:
            upstream_sock.sendall(header_wire + first_body)
        while remaining > 0:
            chunk = client_sock.recv(min(RELAY_CHUNK_BYTES, remaining))
            if not chunk:
                raise ValueError("truncated_body")
            upstream_sock.sendall(chunk)
            remaining -= len(chunk)
        return

    if header_wire:
        upstream_sock.sendall(header_wire)
    if "chunked" in headers.get("transfer-encoding", "").lower():
        buf = bytearray(initial)
        while True:
            crlf = buf.find(b"\r\n")
            while crlf == -1:
                if len(buf) > MAX_CHUNK_HEADER_BYTES:
                    raise ValueError("chunk_header_too_large")
                more = client_sock.recv(RELAY_CHUNK_BYTES)
                if not more:
                    raise ValueError("truncated_chunked_body")
                buf.extend(more)
                crlf = buf.find(b"\r\n")
            if crlf > MAX_CHUNK_HEADER_BYTES:
                raise ValueError("chunk_header_too_large")
            size_tok = bytes(buf[:crlf]).split(b";", 1)[0].strip()
            if not size_tok or not _HEX_DIGITS_RE.fullmatch(size_tok):
                raise ValueError("invalid_chunk_size")
            size = int(size_tok, 16)
            if size < 0 or size > MAX_CHUNK_BYTES:
                raise ValueError("chunk_too_large")
            upstream_sock.sendall(bytes(buf[: crlf + 2]))
            del buf[: crlf + 2]
            if size == 0:
                trailer_bytes = 0
                while True:
                    t_crlf = buf.find(b"\r\n")
                    while t_crlf == -1:
                        if trailer_bytes + len(buf) > MAX_HEADER_BYTES:
                            raise ValueError("chunk_trailer_too_large")
                        more = client_sock.recv(RELAY_CHUNK_BYTES)
                        if not more:
                            raise ValueError("truncated_chunked_body")
                        buf.extend(more)
                        t_crlf = buf.find(b"\r\n")
                    line = bytes(buf[: t_crlf + 2])
                    del buf[: t_crlf + 2]
                    trailer_bytes += len(line)
                    if trailer_bytes > MAX_HEADER_BYTES:
                        raise ValueError("chunk_trailer_too_large")
                    upstream_sock.sendall(line)
                    if line == b"\r\n":
                        return
            remaining = size
            while remaining > 0:
                if buf:
                    take = min(len(buf), remaining)
                    upstream_sock.sendall(bytes(buf[:take]))
                    del buf[:take]
                    remaining -= take
                else:
                    more = client_sock.recv(min(RELAY_CHUNK_BYTES, remaining))
                    if not more:
                        raise ValueError("truncated_chunked_body")
                    upstream_sock.sendall(more)
                    remaining -= len(more)
            while len(buf) < 2:
                more = client_sock.recv(RELAY_CHUNK_BYTES)
                if not more:
                    raise ValueError("truncated_chunked_body")
                buf.extend(more)
            if bytes(buf[:2]) != b"\r\n":
                raise ValueError("invalid_chunk_terminator")
            upstream_sock.sendall(b"\r\n")
            del buf[:2]


class LocalFilteringProxy:
    """Loopback HTTP + CONNECT proxy validating auth, ports, IPs, and pinning resolved IPs."""

    def __init__(
        self,
        *,
        policy: UrlSecurityPolicy,
        dial_validated_ip: DialIpFn | None = None,
        on_event: Callable[..., None] | None = None,
    ) -> None:
        self._policy = policy
        self._dial_fn: DialIpFn = dial_validated_ip or _dial_pinned_ip
        self._on_event = on_event
        self._username = f"sd-{secrets.token_hex(8)}"
        self._password = secrets.token_urlsafe(24)
        expected_raw = f"{self._username}:{self._password}".encode("utf-8")
        self._expected_b64 = base64.b64encode(expected_raw).decode("ascii")
        self._session_creds: dict[str, tuple[str, str, str]] = {}

        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._server_sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._active_sockets: set[socket.socket] = set()
        self._port = 0

        self.auth_rejected_count = 0
        self.blocked_count = 0
        self.allowed_count = 0
        self.pinned_dials: list[tuple[str, int]] = []

    @property
    def host(self) -> str:
        return "127.0.0.1"

    @property
    def port(self) -> int:
        return self._port

    @property
    def credentials(self) -> tuple[str, str]:
        """Return default proxy credentials (no session localhost exemptions)."""
        return self._username, self._password

    def credentials_for_session(self, session_id: str) -> tuple[str, str]:
        """Return stable per-session proxy credentials isolating session exemptions."""
        clean_sid = session_id.strip() if isinstance(session_id, str) else ""
        if not clean_sid:
            return self.credentials
        with self._lock:
            entry = self._session_creds.get(clean_sid)
            if entry is not None:
                return entry[0], entry[1]
            user = f"sd-s-{secrets.token_hex(8)}"
            pwd = secrets.token_urlsafe(24)
            b64 = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
            self._session_creds[clean_sid] = (user, pwd, b64)
            return user, pwd

    def revoke_session_credentials(self, session_id: str) -> None:
        """Drop per-session proxy credentials when a browser session closes."""
        clean_sid = session_id.strip() if isinstance(session_id, str) else ""
        if not clean_sid:
            return
        with self._lock:
            self._session_creds.pop(clean_sid, None)

    def auth_header_value(self, session_id: str | None = None) -> str:
        """Return expected ``Proxy-Authorization`` header value (optionally session-scoped)."""
        if session_id is not None and session_id.strip():
            user, pwd = self.credentials_for_session(session_id)
            b64 = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
            return f"Basic {b64}"
        return f"Basic {self._expected_b64}"

    def _emit(self, event: str, **fields: Any) -> None:
        if callable(self._on_event):
            self._on_event(event, **fields)

    def start(self) -> int:
        """Bind loopback socket on an ephemeral port and start accepting connections."""
        with self._lock:
            if self._server_sock is not None and self._port > 0:
                return self._port
            self._stop_event.clear()
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0))
            srv.listen(64)
            srv.settimeout(0.25)
            self._server_sock = srv
            self._port = int(srv.getsockname()[1])
            thread = threading.Thread(target=self._accept_loop, daemon=True)
            self._accept_thread = thread
            thread.start()
            self._emit("filtering_proxy_started", port=self._port)
            return self._port

    def stop(self) -> None:
        """Stop accepting and close active sockets promptly."""
        self._stop_event.set()
        with self._lock:
            srv = self._server_sock
            self._server_sock = None
            self._port = 0
            thread = self._accept_thread
            self._accept_thread = None
            sockets = list(self._active_sockets)
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _register_socket(self, sock: socket.socket) -> None:
        with self._lock:
            self._active_sockets.add(sock)

    def _unregister_socket(self, sock: socket.socket) -> None:
        with self._lock:
            self._active_sockets.discard(sock)
        try:
            sock.close()
        except OSError:
            pass

    def _accept_loop(self) -> None:
        while not self._stop_event.is_set():
            with self._lock:
                srv = self._server_sock
            if srv is None:
                return
            try:
                client_sock, _addr = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            client_sock.settimeout(15.0)
            self._register_socket(client_sock)
            threading.Thread(
                target=self._serve_client,
                args=(client_sock,),
                daemon=True,
            ).start()

    def _check_proxy_auth(self, headers: dict[str, str]) -> tuple[bytes | None, str | None]:
        """Validate ``Proxy-Authorization`` and return ``(rejection_bytes, authenticated_session_id)``."""
        auth = headers.get("proxy-authorization")
        if not auth:
            with self._lock:
                self.auth_rejected_count += 1
            self._emit("proxy_auth_missing")
            return _RESP_407, None
        parts = auth.strip().split(None, 1)
        if len(parts) != 2 or parts[0].lower() != "basic":
            with self._lock:
                self.auth_rejected_count += 1
            self._emit("proxy_auth_invalid")
            return _RESP_403, None
        token_bytes = parts[1].strip().encode("ascii", "ignore")
        with self._lock:
            session_entries = list(self._session_creds.items())
        for sid, (_user, _pwd, b64) in session_entries:
            if hmac.compare_digest(token_bytes, b64.encode("ascii")):
                return None, sid
        if hmac.compare_digest(token_bytes, self._expected_b64.encode("ascii")):
            return None, None
        with self._lock:
            self.auth_rejected_count += 1
        self._emit("proxy_auth_invalid")
        return _RESP_403, None

    def _connect_pinned(
        self,
        resolved_ips: list[str],
        port: int,
        *,
        allow_tun_fake_ip: bool = False,
        exempt_loopback_host: str | None = None,
        exempt_session_id: str | None = None,
    ) -> socket.socket:
        """Connect only to a validated numeric IP from ``resolved_ips`` without re-resolving."""
        self._policy.check_port(port)
        for addr in resolved_ips:
            if (
                exempt_loopback_host is not None
                and exempt_session_id is not None
                and is_strict_loopback_ip(addr)
                and self._policy.is_session_exempted(exempt_session_id, exempt_loopback_host, port)
            ):
                continue
            blocked, reason = is_blocked_ip(addr, allow_tun_fake_ip=allow_tun_fake_ip)
            if blocked:
                raise BrowserEngineError(
                    "url_blocked",
                    "Resolved IP violates proxy pin policy.",
                    details={"reason": reason or "internal_origin", "exemptable": False},
                )
        pinned_ip = resolved_ips[0]
        sock = self._dial_fn(pinned_ip, port)
        self._register_socket(sock)
        with self._lock:
            self.allowed_count += 1
            self.pinned_dials.append((pinned_ip, port))
        return sock

    def _relay_duplex(self, left: socket.socket, right: socket.socket) -> None:
        """Forward bidirectional bytes between two TCP sockets without touching DNS."""
        left.setblocking(False)
        right.setblocking(False)
        sel = selectors.DefaultSelector()
        try:
            sel.register(left, selectors.EVENT_READ, right)
            sel.register(right, selectors.EVENT_READ, left)
            while not self._stop_event.is_set() and sel.get_map():
                events = sel.select(timeout=0.25)
                for key, _mask in events:
                    src: socket.socket = key.fileobj  # type: ignore[assignment]
                    dst: socket.socket = key.data
                    try:
                        data = src.recv(RELAY_CHUNK_BYTES)
                    except OSError:
                        return
                    if not data:
                        return
                    try:
                        dst.setblocking(True)
                        dst.sendall(data)
                        dst.setblocking(False)
                    except OSError:
                        return
        finally:
            sel.close()

    def _serve_client(self, client_sock: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            head_pair = _read_head_block(client_sock)
            if head_pair is None:
                return
            head_bytes, trailing = head_pair
            lines = head_bytes.split(b"\r\n")
            if not lines or not lines[0]:
                client_sock.sendall(_RESP_400)
                return
            req_parts = lines[0].decode("latin-1").split(" ")
            if len(req_parts) != 3:
                client_sock.sendall(_RESP_400)
                return
            method, target, version = req_parts[0].upper(), req_parts[1], req_parts[2]
            ordered_headers, header_map = _parse_headers(lines[1:])

            auth_err, authed_session_id = self._check_proxy_auth(header_map)
            if auth_err is not None:
                client_sock.sendall(auth_err)
                return

            if method == "CONNECT":
                upstream = self._handle_connect(client_sock, target)
            else:
                upstream = self._handle_http_forward(
                    client_sock,
                    method,
                    target,
                    version,
                    ordered_headers,
                    header_map,
                    trailing,
                    session_id=authed_session_id,
                )
        except BrowserEngineError as exc:
            with self._lock:
                self.blocked_count += 1
            self._emit("proxy_request_blocked", code=exc.code, reason=exc.details.get("reason"))
            try:
                client_sock.sendall(_RESP_403)
            except OSError:
                pass
        except (ValueError, OSError):
            try:
                client_sock.sendall(_RESP_400 if upstream is None else _RESP_502)
            except OSError:
                pass
        finally:
            if upstream is not None:
                self._unregister_socket(upstream)
            self._unregister_socket(client_sock)

    def _handle_connect(self, client_sock: socket.socket, target: str) -> socket.socket:
        host, port = _parse_connect_authority(target)
        norm_host, checked_port, ips = self._policy.validate_authority(host, port, method="CONNECT")
        upstream = self._connect_pinned(
            ips, checked_port, allow_tun_fake_ip=is_tun_fake_ip_eligible_host(norm_host)
        )
        client_sock.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        self._relay_duplex(client_sock, upstream)
        return upstream

    def _handle_http_forward(
        self,
        client_sock: socket.socket,
        method: str,
        target: str,
        version: str,
        ordered_headers: list[tuple[str, str]],
        header_map: dict[str, str],
        trailing: bytes,
        *,
        session_id: str | None = None,
    ) -> socket.socket:
        is_upgrade = "upgrade" in header_map.get("connection", "").lower() and bool(header_map.get("upgrade"))
        full_url = target
        if target.startswith("/"):
            host_hdr = header_map.get("host", "")
            if not host_hdr:
                raise ValueError("missing_host_header")
            full_url = f"http://{host_hdr}{target}"

        split = urlsplit(full_url)
        if split.scheme.lower() != "http":
            raise BrowserEngineError(
                "url_blocked",
                "Only http:// targets may use non-CONNECT forwarding.",
                details={"reason": "blocked_scheme"},
            )
        resource_type = "WebSocket" if is_upgrade else "Document"
        norm_host, port, ips = self._policy.validate_url_target(
            full_url,
            resource_type=resource_type,
            method=method,
            session_id=session_id,
            use_active_exemptions=False,
            referer_url=header_map.get("referer"),
            origin_url=header_map.get("origin"),
        )
        exempt_host = (
            norm_host
            if (session_id is not None and self._policy.is_session_exempted(session_id, norm_host, port))
            else None
        )
        upstream = self._connect_pinned(
            ips,
            port,
            allow_tun_fake_ip=is_tun_fake_ip_eligible_host(norm_host),
            exempt_loopback_host=exempt_host,
            exempt_session_id=session_id,
        )

        origin_target = split.path or "/"
        if split.query:
            origin_target = f"{origin_target}?{split.query}"
        out_lines = [f"{method} {origin_target} {version}"]
        for name, value in ordered_headers:
            lower = name.lower()
            if lower in ("proxy-authorization", "proxy-connection"):
                continue
            if not is_upgrade and lower == "connection":
                continue
            out_lines.append(f"{name}: {value}")
        if not is_upgrade:
            out_lines.append("Connection: close")
        header_wire = ("\r\n".join(out_lines) + "\r\n\r\n").encode("latin-1")
        _forward_request_body(client_sock, upstream, trailing, header_map, header_wire=header_wire)

        resp_head = _read_head_block(upstream)
        if resp_head is None:
            return upstream
        resp_bytes, resp_trailing = resp_head
        resp_headers = _parse_headers(resp_bytes.split(b"\r\n")[1:])[1]
        status_line = resp_bytes.split(b"\r\n", 1)[0].decode("latin-1")
        status_parts = status_line.split(" ", 2)
        status_code = int(status_parts[1]) if len(status_parts) >= 2 and status_parts[1].isdigit() else 0
        if status_code in (301, 302, 303, 307, 308) and "location" in resp_headers:
            self._policy.check_redirect_hop(
                full_url,
                resp_headers["location"],
                resource_type=resource_type,
                method=method,
                session_id=session_id,
                use_active_exemptions=False,
            )
        client_sock.sendall(resp_bytes + b"\r\n\r\n")
        if is_upgrade and status_code == 101:
            if resp_trailing:
                client_sock.sendall(resp_trailing)
            self._relay_duplex(client_sock, upstream)
            return upstream

        cl_raw = resp_headers.get("content-length")
        if cl_raw is not None and cl_raw.strip().isdigit() and method != "HEAD" and status_code not in (204, 304):
            remaining = int(cl_raw.strip())
            if resp_trailing:
                head_chunk = resp_trailing[:remaining]
                client_sock.sendall(head_chunk)
                remaining -= len(head_chunk)
            while remaining > 0 and not self._stop_event.is_set():
                chunk = upstream.recv(min(RELAY_CHUNK_BYTES, remaining))
                if not chunk:
                    break
                client_sock.sendall(chunk)
                remaining -= len(chunk)
            return upstream

        if resp_trailing:
            client_sock.sendall(resp_trailing)
        if method == "HEAD" or status_code in (204, 304):
            return upstream
        while not self._stop_event.is_set():
            chunk = upstream.recv(RELAY_CHUNK_BYTES)
            if not chunk:
                break
            client_sock.sendall(chunk)
        return upstream
