"""Scan model directories and derive one launch configuration per runnable model."""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import tempfile
import urllib.request
from pathlib import Path

from ..domain.launch_command import default_text
from ..domain.model_compatibility import assess_compatibility
from ..domain.model_config import known_facts
from ..domain.trust_remote_code import digests_match
from ..ports.model_code_digest import ModelCodeDigestError
from ..runtime_context import current, expand_user
from .model_code_digest import compute_model_code_digest
from .persistence.model_repository import get_trust_remote_code_map
from .write_gate import GATE, NotActiveError

_LOG = logging.getLogger("local_llm.runtime")
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))

HF_CACHE_PREFIX = "models--"
_MAX_ANSWER = 1 << 20


class ModelBasePortMissingError(RuntimeError):
    """The host did not say where model ports start, so none can be assigned."""


def _base_port() -> int:
    port = current().models_base_port
    if port is None:
        raise ModelBasePortMissingError("models_base_port is missing from the host context")
    return port


def _reserved_ports() -> set[int]:
    """Ports the host keeps for itself; none are assumed when it names none."""
    context = current()
    reserved = set(context.protected_ports)
    if context.gateway_port:
        reserved.add(context.gateway_port)
    return reserved


def read_json(path: Path) -> dict:
    """Return the object in this file, or an empty one when there is none."""
    try:
        return known_facts(json.loads(path.read_text()))
    except Exception:  # noqa: BLE001
        return {}


def _read_template(path: Path) -> str:
    try:
        return path.read_text(errors="ignore")
    except OSError:
        return ""


def _has_custom_code(entry: Path, cfg: dict) -> bool:
    if cfg.get("model_file") is not None:
        return True
    if isinstance(cfg.get("auto_map"), dict) and cfg["auto_map"]:
        return True
    try:
        return any(not name.startswith(".") and name.endswith(".py") for name in os.listdir(entry))
    except OSError:
        return False


def _folders(directory: Path) -> list[Path]:
    """Visible folders inside this one; none when it cannot be listed."""
    try:
        entries = sorted(directory.iterdir())
    except OSError as exc:
        _LOG.warning("models_subdir_unreadable path=%s error=%s", directory, type(exc).__name__)
        return []
    return [entry for entry in entries if not entry.name.startswith(".") and os.path.isdir(entry)]


def _weights_in(entry: Path) -> tuple[list[Path], list[Path]]:
    try:
        ggufs = list(entry.glob("*.gguf")) + list(entry.glob("gguf/*.gguf"))
        safes = list(entry.glob("*.safetensors"))
    except OSError:
        return [], []
    return ggufs, safes


def has_model_weights(path) -> bool:
    ggufs, safes = _weights_in(Path(expand_user(path)))
    return bool(ggufs or safes)


def _hf_identity(dir_name: str):
    if not dir_name.startswith(HF_CACHE_PREFIX):
        return None
    rest = dir_name[len(HF_CACHE_PREFIX) :]
    if not rest:
        return None
    if "--" in rest:
        org, name = rest.split("--", 1)
        return f"{org}/{name}" if org and name else None
    return rest


def _snapshot_dirs(cache_dir: Path) -> list[Path]:
    try:
        return sorted(
            p
            for p in (cache_dir / "snapshots").iterdir()
            if p.is_dir() and not p.name.startswith(".")
        )
    except OSError:
        return []


def _preferred_rev(cache_dir: Path):
    refs = cache_dir / "refs"
    try:
        names = sorted(p for p in refs.iterdir() if p.is_file())
    except OSError:
        return None
    if not names:
        return None
    chosen = next((p for p in names if p.name == "main"), names[0])
    try:
        return chosen.read_text(errors="ignore").strip() or None
    except OSError:
        return None


def found_models(root: Path) -> list[tuple[str, str, str, str]]:
    out: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()

    def add(name: str, path: Path, kind: str, layout: str) -> None:
        if name in seen:
            return
        seen.add(name)
        out.append((name, str(path), kind, layout))

    def kind_of(ggufs, safes) -> str:
        return "gguf" if ggufs else "mlx"

    for child in sorted(root.iterdir()):
        if not os.path.isdir(child) or child.name.startswith("."):
            continue
        ggufs, safes = _weights_in(child)
        if ggufs or safes:
            add(child.name, child, kind_of(ggufs, safes), "flat")
            continue
        identity = _hf_identity(child.name)
        if identity:
            revs = _snapshot_dirs(child)
            preferred = _preferred_rev(child)
            if preferred:
                revs.sort(key=lambda p: p.name != preferred)
            for rev in revs:
                ggufs, safes = _weights_in(rev)
                if ggufs or safes:
                    add(identity, rev, kind_of(ggufs, safes), "hf")
                    break
            continue
        for grand in _folders(child):
            ggufs, safes = _weights_in(grand)
            if ggufs or safes:
                add(
                    f"{child.name}/{grand.name}",
                    grand,
                    kind_of(ggufs, safes),
                    "nested",
                )
    return out


def scan(models_dir: Path) -> list[dict]:
    out = []
    try:
        found = found_models(Path(models_dir))
    except FileNotFoundError:
        _LOG.info("models_dir_missing path=%s", models_dir)
        return out
    except OSError as exc:
        _LOG.warning(
            "models_dir_unreadable path=%s error=%s detail=%s",
            models_dir,
            type(exc).__name__,
            exc,
        )
        return out
    for name, path_str, kind, layout in found:
        entry = Path(path_str)
        ggufs, safes = _weights_in(entry)
        cfg = read_json(entry / "config.json")
        quant = cfg.get("quantization") or {}
        tmpl_text = _read_template(entry / "chat_template.jinja")
        try:
            supports_mtp = any(
                p.is_file()
                and p.name.endswith(".safetensors")
                and "mtp" in p.name.lower()
                for p in entry.iterdir()
            )
        except OSError:
            supports_mtp = False
        try:
            size = sum(f.stat().st_size for f in entry.rglob("*") if f.is_file())
        except OSError:
            size = 0
        out.append(
            {
                "name": name,
                "path": path_str,
                "kind": kind,
                "layout": layout,
                "shards": len(ggufs or safes),
                "size_gb": round(size / 2**30, 1),
                "model_type": cfg.get("model_type", ""),
                "architectures": cfg.get("architectures") or [],
                "layers": cfg.get("num_hidden_layers") or cfg.get("n_layers") or 0,
                "quant_bits": quant.get("bits"),
                "supports_thinking": "enable_thinking" in tmpl_text,
                "supports_effort": "reasoning_effort" in tmpl_text,
                "supports_mtp": supports_mtp,
                "custom_code_detected": _has_custom_code(entry, cfg),
            }
        )
    return out


def name_for_path(path, roots=None):
    if not path:
        return None
    try:
        candidate = Path(expand_user(path))
    except (TypeError, ValueError):
        return None
    for root in roots if roots is not None else current().models_dirs:
        try:
            rel = candidate.relative_to(Path(root))
        except (TypeError, ValueError):
            continue
        parts = rel.parts
        if len(parts) == 1:
            return parts[0]
        if len(parts) == 2 and parts[0] == "gguf":
            return f"gguf/{parts[1]}"
        if len(parts) == 2:
            return f"{parts[0]}/{parts[1]}"
        if len(parts) == 3 and parts[1] == "snapshots":
            identity = _hf_identity(parts[0])
            if identity:
                return identity
    return None


def config_name(name: str) -> str:
    return (name or "").replace("/", "__")


def scan_dirs(dirs) -> tuple[list[dict], list[dict]]:
    out, seen, dups = [], {}, []
    for d in dirs:
        for m in scan(Path(d)):
            prev = seen.get(m["name"])
            if prev:
                dups.append({"name": m["name"], "kept": prev, "skipped": m["path"]})
                continue
            seen[m["name"]] = m["path"]
            out.append(m)
    return out, dups


def classify(models: list[dict]) -> list[dict]:
    layer_counts = [m["layers"] for m in models if m["layers"]]
    median = sorted(layer_counts)[len(layer_counts) // 2] if layer_counts else 0
    for m in models:
        low = m["name"].lower()
        if m.get("kind") == "gguf":
            m["role"] = "needs_llamacpp"
            continue
        if m.get("supports_mtp") or re.search(r"\boq\d|-oq|omlx|mtp", low):
            m["role"] = "needs_omlx"
            continue
        small = m["layers"] and median and m["layers"] * 2 < median
        if small or re.search(r"draft|dflash", low):
            m["role"] = "draft"
            continue
        m["role"] = "main"
    return models


def pair_draft(mains: list[dict], drafts: list[dict]) -> None:
    for m in mains:
        best, best_len = None, 0
        for d in drafts:
            common = os.path.commonprefix([m["name"].lower(), d["name"].lower()])
            if len(common) > best_len and len(common) >= 6:
                best, best_len = d, len(common)
        m["draft"] = best["path"] if best else None
        m["draft_name"] = best["name"] if best else None


def running_ports(existing_ports: dict | None = None) -> dict:
    """Ask the ports models may use which model each one serves; protected ports are never asked."""
    reserved = _reserved_ports()
    base = _base_port()
    candidates = set(range(base, base + 10))
    candidates.update(p for p in (existing_ports or {}).values() if isinstance(p, int) and 0 < p < 65536)
    found: dict[str, int] = {}
    for port in sorted(candidates - reserved):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.05):
                pass
            with _LOCAL_OPENER.open(f"http://127.0.0.1:{port}/v1/models", timeout=0.8) as reply:
                rows = json.loads(reply.read(_MAX_ANSWER)).get("data", [])
        except (OSError, ValueError, AttributeError):
            continue
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and row.get("id"):
                found.setdefault(row["id"], port)
    return found


def _existing_ports(target: Path) -> dict:
    try:
        doc = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        _LOG.warning(
            "models_conf_unreadable path=%s error=%s",
            target,
            type(exc).__name__,
        )
        return {}
    out = {}
    for c in doc.get("configs") or []:
        if not isinstance(c, dict):
            continue
        port = c.get("port")
        if not isinstance(port, int):
            try:
                port = int(port)
            except (TypeError, ValueError):
                continue
        if not 0 < port < 65536:
            continue
        name = (c.get("config") or "").strip()
        path = (c.get("path") or "").strip()
        if name:
            out[name] = port
        if path:
            out[path] = port
    return out


def _live_port(live: dict, m: dict):
    return (
        live.get(m["path"])
        or live.get(m["name"])
        or live.get(os.path.basename(m["path"]))
    )


def _existing_port(existing: dict, m: dict):
    return existing.get(config_name(m["name"])) or existing.get(m["path"])


def _canonical_model_path(path: str) -> str:
    return os.path.realpath(expand_user(path))


def _load_trusted_remote_code_paths() -> frozenset[str]:
    """Read explicitly allowed model paths whose live content digests match."""
    entries = get_trust_remote_code_map() or {}
    allowed: set[str] = set()
    for key, meta in entries.items():
        if not (
            isinstance(meta, dict)
            and meta.get("enabled") is True
            and isinstance(key, str)
            and key
        ):
            continue
        expected_digest = meta.get("code_digest")
        try:
            live_digest = compute_model_code_digest(key)
        except (ModelCodeDigestError, OSError):
            continue
        if digests_match(expected_digest, live_digest):
            allowed.add(_canonical_model_path(key))
    return frozenset(allowed)


def _configuration(model: dict, port: int, engine: str, *, trust_remote_code: bool = False) -> dict:
    entry = {
        "config": config_name(model["name"]),
        "port": port,
        "engine": engine,
        "path": model["path"],
        "draft": (model.get("draft") or "") if engine == "dflash" else "",
        "size_gb": model["size_gb"],
        "supports_thinking": model["supports_thinking"],
        "trust_remote_code": trust_remote_code,
    }
    if engine == "omlx":
        entry["model_id"] = os.path.basename(model["path"])
    has_custom = model.get("custom_code_detected")
    if has_custom is None and model.get("path"):
        model_path = Path(expand_user(str(model["path"])))
        has_custom = _has_custom_code(model_path, read_json(model_path / "config.json"))
    compat = assess_compatibility(
        model_type=model.get("model_type"),
        engine=engine,
        architectures=model.get("architectures"),
        custom_code_detected=bool(has_custom),
        mlx_venv=current().mlx_venv,
    )
    if not compat["runnable"]:
        entry["runnable"] = False
        entry["unsupported_reason"] = compat["unsupported_reason"]
        entry["unsupported_reason_code"] = compat["unsupported_reason_code"]
        entry["suggested_engines"] = compat["suggested_engines"]
    return {**entry, "cmd": default_text(entry)}


def build_configs(
    models: list[dict],
    existing_ports: dict | None = None,
    *,
    trusted_remote_code_paths: frozenset[str] | None = None,
) -> tuple[list[dict], list[dict]]:
    classify(models)
    existing_ports = existing_ports or {}
    trusted_paths = trusted_remote_code_paths or frozenset()
    mains = [m for m in models if m["role"] == "main"]
    omlx_models = [m for m in models if m["role"] == "needs_omlx"]
    drafts = [m for m in models if m["role"] == "draft"]
    pair_draft(mains, drafts)

    omlx_groups: dict[str, list[dict]] = {}
    for m in omlx_models:
        parent = os.path.dirname(os.path.abspath(m["path"]))
        omlx_groups.setdefault(parent, []).append(m)

    live = running_ports(existing_ports=existing_ports)
    reserved = _reserved_ports()
    taken = set(live.values()) | reserved
    for m in (*mains, *omlx_models):
        port = _existing_port(existing_ports, m)
        if port:
            taken.add(port)
    # Claimed ports track what this pass actually assigned so non-shared models never collide.
    claimed = set(reserved)
    next_free = _base_port()

    def alloc_port() -> int:
        nonlocal next_free
        used = taken | claimed
        while next_free in used:
            next_free += 1
        port = next_free
        taken.add(port)
        claimed.add(port)
        next_free += 1
        return port

    main_ports: dict[int, int] = {}
    for idx, m in enumerate(mains):
        live_port = _live_port(live, m)
        if live_port and live_port not in reserved and live_port not in claimed:
            main_ports[idx] = live_port
            claimed.add(live_port)

    group_ports: dict[str, int] = {}
    for parent, group in omlx_groups.items():
        group_port = next((p for m in group if (p := _live_port(live, m)) and p not in reserved), None)
        if group_port is None:
            group_port = next(
                (p for m in group if (p := _existing_port(existing_ports, m)) and p not in reserved and p not in claimed),
                None,
            )
        if group_port is None:
            group_port = alloc_port()
        group_ports[parent] = group_port
        claimed.add(group_port)

    configs = []
    for idx, m in enumerate(mains):
        port = main_ports.get(idx)
        if port is None:
            prev = _existing_port(existing_ports, m)
            if prev and prev not in reserved and prev not in claimed:
                port = prev
                claimed.add(prev)
            else:
                port = alloc_port()
        engine = "dflash" if m["draft"] else "mlx_lm"
        trusted = engine == "mlx_lm" and _canonical_model_path(m["path"]) in trusted_paths
        configs.append(_configuration(m, port, engine, trust_remote_code=trusted))

    for parent, group in omlx_groups.items():
        group_port = group_ports[parent]
        for m in group:
            # A sibling may still run in a server of its own; keep that port.
            configs.append(_configuration(m, _live_port(live, m) or group_port, "omlx"))

    skipped = [
        {"name": m["name"], "role": m["role"], "size_gb": m["size_gb"]}
        for m in models
        if m["role"] not in ("main", "needs_omlx")
    ]
    return configs, skipped


def generate(force: bool = False, models_dirs=None):
    """Rewrite models.json from what is on disk; ports already in use or assigned are kept."""
    if not GATE.is_open:
        raise NotActiveError("plugin is not active")
    context = current()
    conf_path = context.models_conf
    dirs = [Path(expand_user(d)) for d in (context.models_dirs if models_dirs is None else models_dirs)]
    if conf_path.exists() and not force:
        return None
    models, dups = scan_dirs(dirs)
    configs, skipped = build_configs(
        models,
        _existing_ports(conf_path),
        trusted_remote_code_paths=_load_trusted_remote_code_paths(),
    )
    doc = {
        "version": 1,
        "_comment": "Launch configurations found by scanning the model directories. Editable; rescan to rebuild.",
        "models_dirs": [str(d) for d in dirs],
        "models_dir": str(dirs[0]) if dirs else "",
        "configs": configs,
        "skipped": skipped,
        "duplicates": dups,
    }
    encoded = (json.dumps(doc, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    # Scanning can take long, so writing is only claimed for the replacement itself.
    with GATE.writing():
        _replace_if_changed(conf_path, encoded)
    return {
        "path": str(conf_path),
        "configs": configs,
        "skipped": skipped,
        "duplicates": dups,
    }


def _replace_if_changed(target: Path, encoded: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        if target.read_bytes() == encoded:
            return
        previous = target.stat().st_mtime_ns
    except OSError:
        previous = None
    fd, staged = tempfile.mkstemp(prefix=".models-", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
        os.replace(staged, target)
    except BaseException:
        Path(staged).unlink(missing_ok=True)
        raise
    current_stat = target.stat()
    # Readers notice a change by its time, so it must move even on a coarse clock.
    if previous is not None and current_stat.st_mtime_ns <= previous:
        os.utime(target, ns=(current_stat.st_atime_ns, previous + 1000))
