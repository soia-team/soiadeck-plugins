"""Pure-stdlib read-only MaxMind MMDB country lookup with graceful degradation."""

from __future__ import annotations

import ipaddress
import logging
import os
import stat
import struct
import threading
from typing import Any

_LOG = logging.getLogger("local_network.geoip")

_METADATA_MARK = b"\xab\xcd\xef" + b"MaxMind.com"
_METADATA_MAX = 128 * 1024
_CACHE_MAX = 4096
_MAX_MMDB_BYTES = 64 * 1024 * 1024
_MAX_DECODE_DEPTH = 32


def _default_candidates() -> tuple[str, ...]:
    home = os.path.expanduser("~")
    return (
        os.path.join(home, ".config", "clash", "Country.mmdb"),
        os.path.join(home, ".config", "mihomo", "Country.mmdb"),
        os.path.join(home, ".config", "sing-box", "Country.mmdb"),
        os.path.join(home, "Library", "Application Support", "clash", "Country.mmdb"),
        "/usr/local/share/GeoIP/GeoLite2-Country.mmdb",
        "/opt/homebrew/share/GeoIP/GeoLite2-Country.mmdb",
        "/usr/share/GeoIP/GeoLite2-Country.mmdb",
    )


def _read_regular_mmdb(path: str) -> bytes:
    """Open only regular non-symlink MMDB files capped to protect subprocess memory."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    st_link = os.lstat(path)
    if stat.S_ISLNK(st_link.st_mode) or not stat.S_ISREG(st_link.st_mode):
        raise ValueError("MMDB path must be a regular non-symlink file")
    if st_link.st_size > _MAX_MMDB_BYTES:
        raise ValueError("MMDB file exceeds size limit")
    fd = os.open(path, flags)
    try:
        st_open = os.fstat(fd)
        if not stat.S_ISREG(st_open.st_mode):
            raise ValueError("MMDB path must be a regular file")
        if st_open.st_size > _MAX_MMDB_BYTES:
            raise ValueError("MMDB file exceeds size limit")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read(_MAX_MMDB_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > _MAX_MMDB_BYTES:
        raise ValueError("MMDB file exceeds size limit")
    return data


class _Decoder:
    """Minimal MMDB data section decoder with bounded pointer recursion."""

    def __init__(self, buf: bytes, base: int, *, max_depth: int = _MAX_DECODE_DEPTH) -> None:
        self.buf = buf
        self.base = base
        self.max_depth = max_depth

    def _size(self, ctrl: int, off: int) -> tuple[int, int]:
        size = ctrl & 0x1F
        if size < 29:
            return size, off
        if size == 29:
            return 29 + self.buf[off], off + 1
        if size == 30:
            return 285 + struct.unpack(">H", self.buf[off : off + 2])[0], off + 2
        return 65821 + struct.unpack(">I", b"\x00" + self.buf[off : off + 3])[0], off + 3

    def decode(self, off: int, depth: int = 0) -> tuple[Any, int]:
        if depth > self.max_depth:
            raise ValueError("MMDB decode depth exceeded")
        if off < 0 or off >= len(self.buf):
            raise IndexError("MMDB decode offset out of range")
        ctrl = self.buf[off]
        off += 1
        kind = ctrl >> 5
        if kind == 0:
            kind = 7 + self.buf[off]
            off += 1
        if kind == 1:
            return self._pointer(ctrl, off, depth)
        size, off = self._size(ctrl, off)
        if kind == 2:
            return self.buf[off : off + size].decode("utf-8", "replace"), off + size
        if kind in (5, 6, 9, 10):
            return int.from_bytes(self.buf[off : off + size], "big"), off + size
        if kind == 7:
            out: dict[Any, Any] = {}
            for _ in range(size):
                key, off = self.decode(off, depth + 1)
                val, off = self.decode(off, depth + 1)
                out[key] = val
            return out, off
        if kind == 11:
            items: list[Any] = []
            for _ in range(size):
                val, off = self.decode(off, depth + 1)
                items.append(val)
            return items, off
        if kind == 14:
            return bool(size), off
        if kind == 8:
            return int.from_bytes(self.buf[off : off + size], "big", signed=True), off + size
        if kind == 3:
            return struct.unpack(">d", self.buf[off : off + 8])[0], off + 8
        if kind == 15:
            return struct.unpack(">f", self.buf[off : off + 4])[0], off + 4
        return self.buf[off : off + size], off + size

    def _pointer(self, ctrl: int, off: int, depth: int) -> tuple[Any, int]:
        psize = (ctrl >> 3) & 0x03
        if psize == 0:
            val = ((ctrl & 0x07) << 8) | self.buf[off]
            off += 1
        elif psize == 1:
            val = ((ctrl & 0x07) << 16) + struct.unpack(">H", self.buf[off : off + 2])[0] + 2048
            off += 2
        elif psize == 2:
            val = ((ctrl & 0x07) << 24) + struct.unpack(">I", b"\x00" + self.buf[off : off + 3])[0] + 526336
            off += 3
        else:
            val = struct.unpack(">I", self.buf[off : off + 4])[0]
            off += 4
        value, _ = self.decode(self.base + val, depth + 1)
        return value, off


class GeoIpReader:
    """In-memory reader for a single GeoLite2-Country .mmdb file."""

    def __init__(self, path: str) -> None:
        self.buf = _read_regular_mmdb(path)
        tail = self.buf[-_METADATA_MAX:] if len(self.buf) > _METADATA_MAX else self.buf
        mark = tail.rfind(_METADATA_MARK)
        if mark < 0:
            raise ValueError("missing MMDB metadata marker")
        meta_at = len(self.buf) - len(tail) + mark + len(_METADATA_MARK)
        self.meta, _ = _Decoder(self.buf, meta_at).decode(meta_at)
        self.node_count = int(self.meta.get("node_count") or 0)
        self.record_size = int(self.meta.get("record_size") or 0)
        self.ip_version = int(self.meta.get("ip_version") or 6)
        if self.record_size not in (24, 28, 32) or not self.node_count:
            raise ValueError(f"unsupported MMDB record_size={self.record_size}")
        self.node_bytes = self.record_size * 2 // 8
        self.tree_size = self.node_count * self.node_bytes
        self.data_base = self.tree_size + 16
        self.decoder = _Decoder(self.buf, self.data_base)
        self.path = path
        self._cache: dict[str, dict[str, Any] | None] = {}
        self._lock = threading.Lock()

    def info(self) -> dict[str, Any]:
        return {
            "database_type": self.meta.get("database_type"),
            "build_epoch": int(self.meta.get("build_epoch") or 0) or None,
            "ip_version": self.ip_version,
            "node_count": self.node_count,
        }

    def _record(self, node: int, right: int) -> int:
        off = node * self.node_bytes
        b = self.buf
        if self.record_size == 24:
            idx = off + (3 if right else 0)
            return int.from_bytes(b[idx : idx + 3], "big")
        if self.record_size == 28:
            if right:
                return ((b[off + 3] & 0x0F) << 24) | int.from_bytes(b[off + 4 : off + 7], "big")
            return ((b[off + 3] >> 4) << 24) | int.from_bytes(b[off : off + 3], "big")
        idx = off + (4 if right else 0)
        return int.from_bytes(b[idx : idx + 4], "big")

    def get(self, ip_str: str) -> dict[str, Any] | None:
        with self._lock:
            if ip_str in self._cache:
                return self._cache[ip_str]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return None
        if ip.version == 4 and self.ip_version == 6:
            # IPv4 records live under ::ffff:0:0/96 inside IPv6 MMDB trees.
            packed, width = int(ipaddress.IPv6Address("::ffff:" + ip_str)), 128
        else:
            packed, width = int(ip), (32 if ip.version == 4 else 128)

        node = 0
        rec = 0
        for i in range(width):
            if node >= self.node_count:
                break
            bit = (packed >> (width - 1 - i)) & 1
            rec = self._record(node, bit)
            if rec == self.node_count:
                node = rec
                break
            node = rec
        out = None
        if rec > self.node_count:
            off = rec - self.node_count + self.tree_size
            try:
                decoded, _ = self.decoder.decode(off)
                if isinstance(decoded, dict):
                    out = decoded
            except (IndexError, RecursionError, struct.error, ValueError):
                out = None
        with self._lock:
            if len(self._cache) < _CACHE_MAX:
                self._cache[ip_str] = out
        return out

    def country(self, ip_str: str) -> tuple[str | None, str | None]:
        rec = self.get(ip_str)
        if not isinstance(rec, dict):
            return None, None
        for key in ("country", "registered_country", "represented_country"):
            entry = rec.get(key)
            if isinstance(entry, dict) and entry.get("iso_code"):
                names = entry.get("names") or {}
                return str(entry["iso_code"]), str(names.get("zh-CN") or names.get("en") or entry["iso_code"])
        return None, None


class GeoIpLookup:
    """Thread-safe GeoIP lookup configured exclusively via plugin settings."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._reader: GeoIpReader | None = None
        self._error: str | None = None
        self._configured_path: str = ""
        self._loaded_for: str | None = None

    def configure(self, mmdb_path: str | None) -> None:
        clean = str(mmdb_path or "").strip()
        with self._lock:
            if clean != self._configured_path:
                self._configured_path = clean
                self._reader = None
                self._error = None
                self._loaded_for = None

    def _ensure_loaded(self) -> GeoIpReader | None:
        with self._lock:
            if self._loaded_for == self._configured_path:
                return self._reader
            configured = self._configured_path
            self._loaded_for = configured
            target = None
            if configured:
                if configured.lower() in ("off", "none", "0", "disable"):
                    self._error = "geoip_disabled"
                    self._reader = None
                    return None
                if os.path.lexists(configured):
                    target = configured
                else:
                    self._error = "geoip_path_missing"
                    self._reader = None
                    return None
            else:
                for candidate in _default_candidates():
                    if candidate and os.path.lexists(candidate):
                        target = candidate
                        break
            if not target:
                self._error = "database_not_found"
                self._reader = None
                return None
            try:
                self._reader = GeoIpReader(target)
                self._error = None
            except Exception as exc:  # noqa: BLE001
                _LOG.warning("local_network.geoip.load_failed error_type=%s", type(exc).__name__)
                self._reader = None
                self._error = f"{type(exc).__name__}"
            return self._reader

    def ready(self) -> bool:
        return self._ensure_loaded() is not None

    def status(self) -> dict[str, Any]:
        reader = self._ensure_loaded()
        if reader is None:
            return {"ready": False, "error": self._error}
        return {"ready": True, "error": None, **reader.info()}

    def country(self, ip_str: str) -> tuple[str | None, str | None]:
        reader = self._ensure_loaded()
        if reader is None:
            return None, None
        return reader.country(ip_str)
