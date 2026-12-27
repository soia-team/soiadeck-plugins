"""Pure-stdlib PNG/JPEG inspection and bounded image clamping helpers."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import zlib

from .errors import SimulatorError

MAX_SCREENSHOT_EDGE_PX = 1600
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
JPEG_SIGNATURE = b"\xff\xd8"
_JPEG_SOF_MARKERS = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)


def sanitized_subprocess_env() -> dict[str, str]:
    """Return a copy of the process environment without SOIADECK_* or PLUGIN_PROXY_TOKEN."""
    return {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("SOIADECK_") and k != "PLUGIN_PROXY_TOKEN"
    }


def encode_solid_png(width: int, height: int, *, rgba: tuple[int, int, int, int] = (24, 32, 48, 255)) -> bytes:
    """Build a valid in-memory RGBA PNG without external imaging libraries."""
    if width < 1 or height < 1:
        raise ValueError("PNG dimensions must be positive")
    row = b"\x00" + (bytes(rgba) * width)
    raw = row * height
    compressed = zlib.compress(raw, level=6)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", compressed) + _chunk(b"IEND", b"")


def read_png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    """Read (width, height) from a PNG IHDR chunk."""
    if len(png_bytes) < 24 or png_bytes[:8] != PNG_SIGNATURE:
        raise SimulatorError("ios_simulator.simctl_failed", "Screenshot buffer is not a valid PNG image.", http_status=502)
    length, tag = struct.unpack(">I4s", png_bytes[8:16])
    if tag != b"IHDR" or length != 13:
        raise SimulatorError("ios_simulator.simctl_failed", "Screenshot PNG missing valid IHDR header.", http_status=502)
    width, height = struct.unpack(">II", png_bytes[16:24])
    if width < 1 or height < 1:
        raise SimulatorError("ios_simulator.simctl_failed", "Screenshot PNG has invalid dimensions.", http_status=502)
    return int(width), int(height)


def read_jpeg_dimensions(jpeg_bytes: bytes) -> tuple[int, int]:
    """Parse JPEG SOF markers to extract (width, height)."""
    if len(jpeg_bytes) < 4 or jpeg_bytes[:2] != JPEG_SIGNATURE:
        raise SimulatorError("ios_simulator.simctl_failed", "Screenshot buffer is not a valid JPEG image.", http_status=502)
    pos = 2
    total = len(jpeg_bytes)
    while pos + 1 < total:
        if jpeg_bytes[pos] != 0xFF:
            pos += 1
            continue
        while pos < total and jpeg_bytes[pos] == 0xFF:
            pos += 1
        if pos >= total:
            break
        marker = jpeg_bytes[pos]
        pos += 1
        if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
            continue
        if pos + 2 > total:
            break
        seg_len = struct.unpack(">H", jpeg_bytes[pos : pos + 2])[0]
        if seg_len < 2 or pos + seg_len > total:
            break
        if marker in _JPEG_SOF_MARKERS and seg_len >= 7:
            height, width = struct.unpack(">HH", jpeg_bytes[pos + 3 : pos + 7])
            if width > 0 and height > 0:
                return int(width), int(height)
            break
        pos += seg_len
    raise SimulatorError("ios_simulator.simctl_failed", "Could not determine JPEG dimensions.", http_status=502)


def read_image_dimensions(data: bytes, mime_type: str) -> tuple[int, int]:
    """Read (width, height) from PNG or JPEG bytes."""
    if mime_type == "image/jpeg" or data[:2] == JPEG_SIGNATURE:
        return read_jpeg_dimensions(data)
    return read_png_dimensions(data)


def _paeth_predictor(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _sips_resize_bytes(image_bytes: bytes, suffix: str, max_edge: int) -> bytes | None:
    sips = shutil.which("sips")
    if not sips:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="sdm-ios-img-") as tmp:
            src = Path(tmp) / f"src{suffix}"
            dst = Path(tmp) / f"dst{suffix}"
            src.write_bytes(image_bytes)
            proc = subprocess.run(
                [sips, "-Z", str(int(max_edge)), str(src), "--out", str(dst)],
                capture_output=True,
                timeout=10.0,
                check=False,
                shell=False,
                env=sanitized_subprocess_env(),
            )
            if proc.returncode != 0 or not dst.is_file():
                return None
            return dst.read_bytes()
    except (OSError, subprocess.SubprocessError):
        return None


def clamp_png_max_edge(png_bytes: bytes, *, max_edge: int = MAX_SCREENSHOT_EDGE_PX) -> tuple[bytes, int, int]:
    """Clamp PNG so max(width, height) <= max_edge using in-memory resizing first."""
    width, height = read_png_dimensions(png_bytes)
    if max(width, height) <= max_edge:
        return png_bytes, width, height

    # Use native macOS sips when available because simulator Retina PNGs can be large.
    resized = _sips_resize_bytes(png_bytes, ".png", max_edge)
    if resized is not None:
        try:
            new_w, new_h = read_png_dimensions(resized)
            if max(new_w, new_h) <= max_edge:
                return resized, new_w, new_h
        except SimulatorError:
            pass

    bit_depth, color_type, comp_method, filter_method, interlace = struct.unpack(">BBBBB", png_bytes[24:29])
    channels_by_type = {0: 1, 2: 3, 4: 2, 6: 4}
    if (
        bit_depth != 8
        or comp_method != 0
        or filter_method != 0
        or interlace != 0
        or color_type not in channels_by_type
    ):
        raise SimulatorError(
            "ios_simulator.simctl_failed",
            "Screenshot exceeded maximum edge and could not be resized cleanly.",
            http_status=502,
            details={"width": width, "height": height, "max_edge": max_edge},
        )

    pos = 8
    idat_parts: list[bytes] = []
    while pos + 8 <= len(png_bytes):
        chunk_len, chunk_type = struct.unpack(">I4s", png_bytes[pos : pos + 8])
        data_start = pos + 8
        data_end = data_start + chunk_len
        if data_end + 4 > len(png_bytes):
            break
        if chunk_type == b"IDAT":
            idat_parts.append(png_bytes[data_start:data_end])
        elif chunk_type == b"IEND":
            break
        pos = data_end + 4

    channels = channels_by_type[color_type]
    stride = width * channels
    raw = zlib.decompress(b"".join(idat_parts))
    if len(raw) < height * (stride + 1):
        raise SimulatorError("ios_simulator.simctl_failed", "Corrupted PNG scanline buffer.", http_status=502)

    rows: list[bytes] = []
    prev = bytearray(stride)
    offset = 0
    for _ in range(height):
        flt = raw[offset]
        offset += 1
        scan = bytearray(raw[offset : offset + stride])
        offset += stride
        if flt == 1:
            for i in range(channels, stride):
                scan[i] = (scan[i] + scan[i - channels]) & 0xFF
        elif flt == 2:
            for i in range(stride):
                scan[i] = (scan[i] + prev[i]) & 0xFF
        elif flt == 3:
            for i in range(stride):
                left = scan[i - channels] if i >= channels else 0
                scan[i] = (scan[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif flt == 4:
            for i in range(stride):
                left = scan[i - channels] if i >= channels else 0
                up = prev[i]
                up_left = prev[i - channels] if i >= channels else 0
                scan[i] = (scan[i] + _paeth_predictor(left, up, up_left)) & 0xFF
        elif flt != 0:
            raise SimulatorError("ios_simulator.simctl_failed", "Unsupported PNG filter type during clamping.", http_status=502)
        rows.append(bytes(scan))
        prev = scan

    scale = max(width, height) / float(max_edge)
    new_w = max(1, min(max_edge, int(round(width / scale))))
    new_h = max(1, min(max_edge, int(round(height / scale))))
    out_raw = bytearray()
    for ny in range(new_h):
        sy = min(height - 1, int(ny * height / new_h))
        src_row = rows[sy]
        out_raw.append(0)
        for nx in range(new_w):
            sx = min(width - 1, int(nx * width / new_w)) * channels
            out_raw.extend(src_row[sx : sx + channels])

    compressed = zlib.compress(bytes(out_raw), level=6)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", new_w, new_h, 8, color_type, 0, 0, 0)
    clamped = PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", compressed) + _chunk(b"IEND", b"")
    return clamped, new_w, new_h


def clamp_image_max_edge(
    data: bytes,
    mime_type: str,
    *,
    max_edge: int = MAX_SCREENSHOT_EDGE_PX,
) -> tuple[bytes, int, int, str]:
    """Clamp PNG or JPEG bytes so max(width, height) <= max_edge."""
    if mime_type == "image/jpeg" or data[:2] == JPEG_SIGNATURE:
        width, height = read_jpeg_dimensions(data)
        if max(width, height) <= max_edge:
            return data, width, height, "image/jpeg"
        resized = _sips_resize_bytes(data, ".jpg", max_edge)
        if resized is not None:
            try:
                new_w, new_h = read_jpeg_dimensions(resized)
                return resized, new_w, new_h, "image/jpeg"
            except SimulatorError:
                pass
        return data, width, height, "image/jpeg"
    clamped, width, height = clamp_png_max_edge(data, max_edge=max_edge)
    return clamped, width, height, "image/png"
