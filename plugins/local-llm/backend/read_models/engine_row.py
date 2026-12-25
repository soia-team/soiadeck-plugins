from __future__ import annotations

from ..messages import say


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
        **say("desc", meta.get("desc")),
        "upgrade_command": upgrade,
    }


def accel_rows(ready, drafts):
    return [
        {
            **say("name", "accel.dflash.name"),
            "engine": "dflash",
            "ready": ready.get("dflash", False),
            "drafts": drafts,
            **say("needs", "accel.dflash.needs"),
            **(
                say("note", "accel.dflash.drafts", drafts=", ".join(drafts))
                if drafts
                else say("note", "accel.dflash.no_draft")
            ),
        },
        {
            **say("name", "accel.omlx.name"),
            "engine": "omlx",
            "ready": ready.get("omlx", False),
            **say("needs", "accel.omlx.needs"),
            **say("note", "accel.omlx.note"),
        },
    ]


def venv_row(venv, exists, source, *, visible: bool = True):
    return {"path": venv, "exists": exists, **say("source", source), "visible": visible}
