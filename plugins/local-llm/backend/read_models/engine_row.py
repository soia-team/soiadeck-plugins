from __future__ import annotations

def is_mlx_only_engine(meta: dict | None) -> bool:
    """Return True when an engine exclusively serves MLX models."""
    formats = [str(f).strip().upper() for f in ((meta or {}).get("formats") or []) if f]
    return bool(formats) and all(f == "MLX" for f in formats)


def hw_is_apple_silicon(hw) -> bool:
    """Read Apple Silicon capability from HardwareProfilePort."""
    fn = getattr(hw, "is_apple_silicon", None)
    return bool(fn()) if callable(fn) else True


def hw_homebrew_prefix(hw) -> str | None:
    """Read active or default Homebrew prefix from HardwareProfilePort."""
    fn = getattr(hw, "homebrew_prefix", None)
    return fn() if callable(fn) else None


def engine_row(name, exe, meta, probed, version, pip):
    upgrade = None
    if meta.get("manager") == "brew":
        upgrade = f"brew upgrade {meta['package']}"
    elif meta.get("manager") == "pip":
        upgrade = f"{pip} install -U {meta['package']}"
    return {
        "name": name,
        "exe": exe,
        "installed": bool(probed.get("installed")),
        "path": probed.get("path"),
        "how": probed.get("how"),
        "how_code": probed.get("how_code"),
        "how_args": probed.get("how_args"),
        "version": version,
        "manager": meta.get("manager"),
        "package": meta.get("package"),
        "formats": meta.get("formats") or [],
        "desc": meta.get("desc"),
        "upgrade_command": upgrade,
    }


def accel_rows(ready, drafts):
    return [
        {
            "name": "DFlash 投机解码",
            "engine": "dflash",
            "ready": ready.get("dflash", False),
            "drafts": drafts,
            "needs": "dflash 引擎 + 一个 draft 模型",
            "note": (
                f"本机的 draft：{'、'.join(drafts)}"
                if drafts
                else "本机还没有 draft 角色的模型，装了引擎也用不上"
            ),
        },
        {
            "name": "MTP 多 token 预测",
            "engine": "omlx",
            "ready": ready.get("omlx", False),
            "needs": "omlx 引擎 + 带 MTP 的模型权重",
            "note": "模型侧要 -mtp 那类权重，普通量化版没有 MTP 头",
        },
    ]


def venv_row(venv, exists, source, *, visible: bool = True):
    return {"path": venv, "exists": exists, "source": source, "visible": visible}
