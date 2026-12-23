"""Machine capacity: memory budget, chip, disk use and how well a model fits."""

from __future__ import annotations

from collections import OrderedDict
import os
import platform
import re
import shutil
import sys
import threading
import time

from ..runtime_context import current
from .commands import run

_DU_CACHE_MAX = 64
_du_cache: OrderedDict[str, tuple[float, str, int | None]] = OrderedDict()
_du_cache_lock = threading.Lock()

def human_size(b):
    if b >= 2**30:
        return f"{b / 2**30:.1f}G"
    if b >= 2**20:
        return f"{b / 2**20:.0f}M"
    return f"{b / 2**10:.0f}K"


def du_size(path):
    now = time.time()
    with _du_cache_lock:
        hit = _du_cache.get(path)
        if hit and now - hit[0] < 60:
            _du_cache.move_to_end(path)
            return hit[1], hit[2]
    target = path
    if os.path.islink(path) and os.path.isdir(path):
        target = path.rstrip(os.sep) + os.sep
    out = run(["du", "-sk", target], timeout=30)
    try:
        b = int(out.split("\t")[0].strip()) * 1024
        human = human_size(b)
    except (ValueError, IndexError):
        human, b = "?", None
    with _du_cache_lock:
        _du_cache[path] = (time.time(), human, b)
        _du_cache.move_to_end(path)
        while len(_du_cache) > _DU_CACHE_MAX:
            _du_cache.popitem(last=False)
    return human, b


_memsize = [None]

HW_PLATFORM = sys.platform

HW_SUPPORTED = HW_PLATFORM == "darwin"

LOW_MEMORY_THRESHOLD_BYTES = 8 << 30

HW_UNSUPPORTED_NOTE = (
    f"适配判定目前只支持 macOS 和 Linux（当前 {HW_PLATFORM}）。"
    "无法读取可用内存或显存，所以这里不给判定。模型大小、格式、下载这些照常可用。"
)


def is_apple_silicon() -> bool:
    """Return True only on macOS Apple Silicon (arm64)."""
    return (
        sys.platform.strip().lower() == "darwin"
        and platform.machine().strip().lower()
        in (
            "arm64",
            "aarch64",
        )
    )


def homebrew_prefix() -> str | None:
    """Return the active Homebrew prefix, falling back to the platform default on macOS."""
    brew_path = shutil.which("brew", path=current().child_env().get("PATH"))
    if brew_path:
        try:
            parent = os.path.dirname(os.path.realpath(brew_path))
            if os.path.basename(parent) == "bin":
                return os.path.dirname(parent)
        except OSError:
            pass
    if is_apple_silicon():
        return "/opt/homebrew"
    if HW_PLATFORM == "darwin":
        return "/usr/local"
    return None


def _parse_meminfo_bytes(key: str) -> int | None:
    if HW_PLATFORM != "linux":
        return None
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith(f"{key}:"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        return int(parts[1]) * 1024
    except OSError:
        return None
    return None


def total_mem():
    if _memsize[0] is None:
        if HW_SUPPORTED:
            out = run(["sysctl", "-n", "hw.memsize"], timeout=5)
            _memsize[0] = int(out) if out.isdigit() else 0
        elif HW_PLATFORM == "linux":
            _memsize[0] = _parse_meminfo_bytes("MemTotal") or 0
        else:
            _memsize[0] = 0
    return _memsize[0]


def low_memory(total: int | None = None) -> bool:
    """Return True when total physical memory is known and at or below 8 GiB."""
    mem = total_mem() if total is None else total
    return bool(mem and mem <= LOW_MEMORY_THRESHOLD_BYTES)


def available_mem() -> int | None:
    """Best-effort available system memory in bytes (not cached)."""
    if HW_SUPPORTED:
        out = run(["vm_stat"], timeout=5)
        page_size, pages = _parse_vm_stat_pages(out)
        if not page_size:
            return None
        reclaimable = (
            pages.get("Pages free", 0)
            + pages.get("Pages inactive", 0)
            + pages.get("Pages speculative", 0)
            + pages.get("Pages purgeable", 0)
        )
        return reclaimable * page_size if reclaimable > 0 else None
    if HW_PLATFORM == "linux":
        return _parse_meminfo_bytes("MemAvailable")
    return None


_VRAM_TOTAL_RE = re.compile(r"VRAM\s*\(Total\)\s*:\s*([\d.]+)\s*(TB|GB|MB|KB)", re.I)
_vram_cache = [None, False]


def vram_bytes() -> int | None:
    """Discrete GPU VRAM in bytes when reported on non-Apple Silicon macOS."""
    if is_apple_silicon() or not HW_SUPPORTED:
        return None
    if not _vram_cache[1]:
        out = run(["system_profiler", "SPDisplaysDataType"], timeout=5)
        found: int | None = None
        if out and "<error" not in out:
            factors = {"KB": 1 << 10, "MB": 1 << 20, "GB": 1 << 30, "TB": 1 << 40}
            vals = []
            for num, unit in _VRAM_TOTAL_RE.findall(out):
                try:
                    vals.append(int(float(num) * factors[unit.upper()]))
                except (ValueError, KeyError):
                    continue
            if vals:
                found = max(vals)
        _vram_cache[0] = found
        _vram_cache[1] = True
    return _vram_cache[0]


FIT_TIERS = ((35, "宽裕"), (55, "合适"), (75, "紧张"), (None, "超限"))

_KV_ELEM_BYTES = 2
_ACT_BYTES_PER_HIDDEN = 4
_FRAMEWORK_OVERHEAD = 800 << 20
_FIT_CTX_TIERS = (4096, 32768, 131072)

FIT_DEFAULT_CTX = 32768
FIT_COMFORT_PCT = FIT_TIERS[1][0]

_GPU_LIMIT_BIG_MEM = 36 << 30
_gpu_limit_cache = [None]


def invalidate_gpu_limit_cache() -> None:
    """Clear the cached memory ceiling so the next probe re-reads hardware state."""
    _gpu_limit_cache[0] = None
    _vram_cache[0] = None
    _vram_cache[1] = False


def gpu_limit():
    """Model memory budget: unified memory on Apple Silicon, VRAM/available RAM elsewhere."""
    if _gpu_limit_cache[0] is None:
        apple = is_apple_silicon()
        total = total_mem()
        if apple:
            out = run(["sysctl", "-n", "iogpu.wired_limit_mb"], timeout=5).strip()
            mb = int(out) if out.isdigit() else 0
            if mb > 0:
                limit, src = mb * (1 << 20), f"sysctl iogpu.wired_limit_mb={mb}"
            elif total > _GPU_LIMIT_BIG_MEM:
                limit, src = total - (total // 8) * 2, "macOS 默认：总内存 − 2/8"
            elif total:
                limit, src = int(total * 0.75), "macOS 默认：总内存 × 75%"
            else:
                limit, src = 0, "读不到 hw.memsize"
            _gpu_limit_cache[0] = {
                "bytes": limit,
                "human": human_size(limit) if limit else None,
                "source": src,
                "wired_mb": mb,
                "supported": bool(limit),
                "platform": HW_PLATFORM,
                "is_apple_silicon": True,
                "memory_kind": "unified",
                "available_bytes": None,
                "available_human": None,
                "vram_bytes": None,
                "vram_human": None,
                "low_memory": low_memory(total),
            }
            return _gpu_limit_cache[0]

        avail = available_mem()
        vram = vram_bytes()
        if vram and vram > 0:
            limit, src = vram, f"估算：独立显存 {human_size(vram)}"
        elif avail and avail > 0:
            limit, src = avail, f"估算：可用内存 {human_size(avail)}"
        elif total and total > 0:
            limit, src = int(total * 0.5), "估算：系统内存 × 50%（未探测到独立显存）"
        else:
            _gpu_limit_cache[0] = {
                "bytes": 0,
                "human": None,
                "wired_mb": 0,
                "supported": False,
                "platform": HW_PLATFORM,
                "source": HW_UNSUPPORTED_NOTE,
                "is_apple_silicon": False,
                "memory_kind": "estimated",
                "available_bytes": None,
                "available_human": None,
                "vram_bytes": None,
                "vram_human": None,
                "low_memory": False,
            }
            return _gpu_limit_cache[0]

        _gpu_limit_cache[0] = {
            "bytes": limit,
            "human": human_size(limit) if limit else None,
            "source": src,
            "wired_mb": 0,
            "supported": True,
            "platform": HW_PLATFORM,
            "is_apple_silicon": False,
            "memory_kind": "estimated",
            "available_bytes": avail,
            "available_human": human_size(avail) if avail else None,
            "vram_bytes": vram,
            "vram_human": human_size(vram) if vram else None,
            "low_memory": low_memory(total),
        }
    return _gpu_limit_cache[0]


def machine_key():
    return f"mem{total_mem()}-gpu{gpu_limit()['bytes']}"


def fit_label(pct):
    return next(name for limit, name in FIT_TIERS if limit is None or pct < limit)


def kv_bytes_per_token(arch):
    if not arch:
        return None
    try:
        klen, vlen = arch["k_len"], arch["v_len"]
        return (klen + vlen) * arch["kv_heads"] * arch["layers"] * _KV_ELEM_BYTES
    except (KeyError, TypeError):
        return None


def fit_need_bytes(weight, arch, ctx):
    per_tok = kv_bytes_per_token(arch)
    hidden = (arch or {}).get("hidden")
    if per_tok is None or not hidden or not weight:
        return None
    return (
        weight
        + per_tok * ctx
        + ctx * hidden * _ACT_BYTES_PER_HIDDEN
        + _FRAMEWORK_OVERHEAD
    )


def ctx_label(ctx):
    if ctx and ctx % (1 << 20) == 0:
        return f"{ctx >> 20}M"
    if ctx and ctx % 1024 == 0:
        return f"{ctx // 1024}K"
    return str(ctx)


def fit_curve(weight, arch):
    gl = gpu_limit()
    if not gl.get("supported"):
        return None, None, None
    limit = gl["bytes"]
    per_tok = kv_bytes_per_token(arch)
    hidden = (arch or {}).get("hidden")
    if not limit or not weight or per_tok is None or not hidden:
        return None, None
    ctx_max = arch.get("ctx_max") or 0
    tiers = {c for c in _FIT_CTX_TIERS if not ctx_max or c <= ctx_max}
    if ctx_max:
        tiers.add(ctx_max)
    tiers = sorted(tiers)
    if not tiers:
        return None, None
    default_ctx = max([c for c in tiers if c <= FIT_DEFAULT_CTX] or [tiers[0]])
    curve = []
    for c in tiers:
        need = fit_need_bytes(weight, arch, c)
        pct = round(need / limit * 100)
        row = {
            "ctx": c,
            "label": ctx_label(c),
            "need_bytes": need,
            "need_human": human_size(need),
            "pct": pct,
            "fit": fit_label(pct),
        }
        if c == default_ctx:
            row["default"] = True
        if ctx_max and c == ctx_max:
            row["model_max"] = True
        curve.append(row)
    per_ctx = per_tok + hidden * _ACT_BYTES_PER_HIDDEN
    over = next((lim for lim, _n in FIT_TIERS if lim is not None and lim >= 75), 75)
    budget = limit * over / 100.0
    by_machine = max(0, int((budget - weight - _FRAMEWORK_OVERHEAD) // per_ctx))
    if ctx_max and by_machine >= ctx_max:
        return curve, ctx_max, "model"
    return curve, by_machine, "machine"


def max_ctx_human(max_ctx):
    if not max_ctx:
        return "0"
    return f"~{max_ctx // 1024}K" if max_ctx >= 1024 else f"~{max_ctx}"


def machine_fit(nbytes):
    """Machine fit estimate; returns None when memory ceiling is unavailable."""
    limit = gpu_limit()
    if not limit.get("supported"):
        return None
    total = total_mem()
    if not nbytes or not limit["bytes"]:
        return None
    pct = round(nbytes / limit["bytes"] * 100)
    if limit.get("memory_kind") == "unified":
        note = (
            f"约占 GPU 可用上限 {pct}%（可用 {limit['human']}，"
            f"总内存 {human_size(total)}；只按权重估算，未含 KV cache）"
        )
    else:
        note = (
            f"约占可用内存/显存估算上限 {pct}%（估算上限 {limit['human']}，"
            f"系统内存 {human_size(total)}；只按权重估算，未含 KV cache）"
        )
    return {
        "label": fit_label(pct),
        "pct": pct,
        "basis": "size-only",
        "note": note,
    }

def gpu_pct():
    ig = run(["ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"], timeout=8)
    hits = re.findall(r'"Device Utilization %"=(\d+)', ig)
    return max(int(h) for h in hits) if hits else None


_chip = [None]
_cores = [None]


def chip_name() -> str:
    """Return and cache the local CPU brand string without re-probing sysctl."""
    if _chip[0] is None and not HW_SUPPORTED:
        _chip[0] = ""
    if _chip[0] is None:
        out = run(["sysctl", "-n", "machdep.cpu.brand_string"], timeout=5)
        _chip[0] = out if out and "<error" not in out else "未知芯片"
    return _chip[0]


def _parse_vm_stat_pages(out):
    page = re.search(r"page size of (\d+)", out)
    if not page:
        return None, {}
    names = (
        "Pages free",
        "Pages active",
        "Pages inactive",
        "Pages speculative",
        "Pages wired down",
        "Pages purgeable",
        "Anonymous pages",
        "Pages occupied by compressor",
    )
    pages = {}
    for name in names:
        mm = re.search(rf"{re.escape(name)}:\s*(\d+)", out)
        if mm:
            pages[name] = int(mm.group(1))
    return int(page.group(1)), pages


def storage_machine_key() -> str | None:
    """Key stored beside cached fit verdicts; it must not change between versions."""
    mem = run(["sysctl", "-n", "hw.memsize"], timeout=5)
    if not mem.isdigit():
        return None
    wired = run(["sysctl", "-n", "iogpu.wired_limit_mb"], timeout=5)
    return f"mem{mem}:wired{wired if wired.isdigit() else '0'}"


class HardwareProfileAdapter:
    platform = HW_PLATFORM
    supported = HW_SUPPORTED
    unsupported_note = HW_UNSUPPORTED_NOTE

    chip = staticmethod(chip_name)
    total_mem = staticmethod(total_mem)
    gpu_limit = staticmethod(gpu_limit)
    is_apple_silicon = staticmethod(is_apple_silicon)
    homebrew_prefix = staticmethod(homebrew_prefix)
    machine_key = staticmethod(machine_key)
    human_size = staticmethod(human_size)
    invalidate = staticmethod(invalidate_gpu_limit_cache)


class FitCalculatorAdapter:
    tiers = FIT_TIERS
    comfort_pct = FIT_COMFORT_PCT
    default_ctx = FIT_DEFAULT_CTX

    label = staticmethod(fit_label)
    need_bytes = staticmethod(fit_need_bytes)
    curve = staticmethod(fit_curve)
    max_ctx_human = staticmethod(max_ctx_human)
    machine_fit = staticmethod(machine_fit)


class GpuProbeAdapter:
    gpu_pct = staticmethod(gpu_pct)
