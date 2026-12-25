"""Helpers extracted from model runtime service to keep service module bounded."""

from __future__ import annotations

import json
import logging
import os
import threading
import time

from ..messages import Message
from ..redaction import redact_line
from ..service.model_ownership import model_path_keys

_LOG = logging.getLogger("local_llm.runtime")

AUTO_CONFIG_ROLES = frozenset({"main", "needs_omlx"})
_DIR_SCAN_LOG_INTERVAL_S = 300.0
_OMLX_ROW_TTL_S = 5.0
_MAX_ANSWER = 1 << 20
_DIR_SCAN_LOG_LOCK = threading.Lock()
_DIR_SCAN_LAST_LOG: dict[tuple[str, str, int | None], float] = {}
_DIR_MISSING_LOGGED: set[str] = set()


def resolve_scan_dirs(paths) -> list:
    """Return live configured or auto-discovered model directories, falling back to startup dirs."""
    configured = paths.configured_dirs()
    if configured:
        return list(configured)
    return list(paths.startup_dirs())


def log_dir_missing(root: str) -> None:
    """Log a missing model directory once per process at INFO level."""
    key = str(root)
    with _DIR_SCAN_LOG_LOCK:
        if key in _DIR_MISSING_LOGGED:
            return
        _DIR_MISSING_LOGGED.add(key)
    _LOG.info("models_dir_missing path=%s", root)


def log_dir_scan_error(root: str, exc: OSError) -> None:
    """Log an unreadable model directory in English."""
    errno = getattr(exc, "errno", None)
    key = (str(root), type(exc).__name__, errno)
    now = time.monotonic()
    with _DIR_SCAN_LOG_LOCK:
        last = _DIR_SCAN_LAST_LOG.get(key)
        if last is not None and now - last < _DIR_SCAN_LOG_INTERVAL_S:
            return
        _DIR_SCAN_LAST_LOG[key] = now
    _LOG.warning(
        "models_dir_scan_failed path=%s error=%s errno=%s",
        root,
        type(exc).__name__,
        errno,
    )


def collect_gguf_assets(paths, fs, out: list, seen: set[str]) -> None:
    """Append standalone `.gguf` files under each model root's `gguf/` subdirectory."""
    for root in resolve_scan_dirs(paths):
        gdir = os.path.join(root, "gguf")
        if not fs.is_dir(gdir):
            continue
        try:
            gfiles = sorted(fs.list_dir(gdir))
        except OSError:
            continue
        for fname in gfiles:
            fpath = os.path.join(gdir, fname)
            if (
                fname.startswith(".")
                or fname.endswith(".aria2")
                or not fs.is_file(fpath)
                or not fname.endswith(".gguf")
            ):
                continue
            name = "gguf/" + fname
            if name in seen:
                continue
            seen.add(name)
            out.append((name, fpath, "GGUF", fs.mtime(fpath)))


def maybe_autogenerate_configs(
    rows: dict,
    dirty: list[str],
    *,
    attempted: set[str],
    config_gen,
    startup_dirs,
    lookup_config,
    norm_path,
) -> None:
    """Auto-generate models.json entries once for launchable models missing config."""
    missing_paths: list[str] = []
    for row in rows.values():
        if row.get("role") in AUTO_CONFIG_ROLES and row.get("config") is None:
            npath = norm_path(row.get("path"))
            if npath and npath not in attempted:
                missing_paths.append(npath)
    if not missing_paths or config_gen is None:
        return

    attempted.update(missing_paths)
    try:
        config_gen.generate(models_dirs=startup_dirs(), force=True)
        _LOG.info("auto_config_generated missing_count=%d", len(missing_paths))
    except Exception as exc:  # noqa: BLE001
        _LOG.warning(
            "auto_config_generate_failed error=%s missing_count=%d",
            type(exc).__name__,
            len(missing_paths),
        )
        return

    for name, row in rows.items():
        cfg, port = lookup_config(name, row["path"])
        if cfg is not None:
            npath = norm_path(row.get("path"))
            if npath:
                attempted.discard(npath)
        if (row.get("config"), row.get("port")) != (cfg, port):
            row["config"], row["port"] = cfg, port
            if name not in dirty:
                dirty.append(name)


def parse_plain_completion(http, url: str, payload: dict):
    """Issue non-streaming probe fallback and extract (ok, text, completion_tokens)."""
    try:
        resp = http.open_model_probe(url, payload, timeout=60)
        try:
            data = json.loads(resp.read(_MAX_ANSWER).decode("utf-8", "replace"))
        finally:
            resp.close()
    except Exception:  # noqa: BLE001
        return False, "", None
    choices = data.get("choices") or [{}]
    msg = choices[0].get("message") or {}
    text = (
        msg.get("content") or msg.get("reasoning_content") or msg.get("reasoning") or ""
    ).strip()
    done = (data.get("usage") or {}).get("completion_tokens")
    return bool(text or done), text, done


def read_sse_completion(http, url: str, payload: dict, t0: float, *, deadline_s: float):
    """Read OpenAI-compatible SSE stream -> (status, ttft, content, reasoning, tokens)."""
    ttft, parts, think, chunks, usage_done = None, [], [], 0, None
    deadline = t0 + deadline_s
    resp = http.open_model_probe(url, payload, timeout=60)
    try:
        status = resp.status
        for line in resp:
            if time.monotonic() > deadline:
                break
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            body = line[5:].strip()
            if body == b"[DONE]":
                break
            try:
                obj = json.loads(body.decode("utf-8", "replace"))
            except ValueError:
                continue
            u = obj.get("usage")
            if isinstance(u, dict) and u.get("completion_tokens") is not None:
                usage_done = u["completion_tokens"]
            for ch in obj.get("choices") or []:
                d = ch.get("delta") or {}
                piece = d.get("content")
                mind = d.get("reasoning_content") or d.get("reasoning")
                if not piece and not mind:
                    continue
                if ttft is None:
                    ttft = time.monotonic() - t0
                if mind:
                    think.append(mind)
                if piece:
                    parts.append(piece)
                    chunks += 1
    finally:
        resp.close()
    return (
        status,
        ttft,
        "".join(parts).strip(),
        "".join(think).strip(),
        usage_done if usage_done is not None else (chunks or None),
    )


def served_model_ids(http, port: int, timeout: float = 3.0) -> list[str]:
    """Read model ids exposed by a local inference endpoint's /v1/models."""
    probe = getattr(http, "probe_json", None)
    if not callable(probe):
        return []
    try:
        status, doc = probe(f"http://127.0.0.1:{port}/v1/models", timeout=timeout)
    except Exception:  # noqa: BLE001 probe failures degrade to no ids
        return []
    if status != 200 or not isinstance(doc, dict):
        return []
    out = []
    for item in doc.get("data") or []:
        if not isinstance(item, dict):
            continue
        mid = item.get("id")
        if isinstance(mid, str) and mid:
            out.append(mid)
    return out


def asset_matches_served_id(served_id, asset, spec=None) -> bool:
    """Match a /v1/models id to an asset path or its oMLX basename id."""
    if not isinstance(served_id, str) or not served_id:
        return False
    path = asset.get("path")
    keys = {k for k in model_path_keys(path) if k}
    if isinstance(spec, dict) and spec.get("model"):
        keys.update(k for k in model_path_keys(spec.get("model")) if k)
    if keys & {k for k in model_path_keys(served_id) if k}:
        return True
    if "/" in served_id or "\\" in served_id:
        return False
    labels = {asset.get("name")}
    if path:
        labels.add(os.path.basename(path))
    if isinstance(spec, dict) and spec.get("model_id"):
        labels.add(str(spec["model_id"]))
    return served_id in labels


def claim_running_by_served_model(
    asset,
    spec,
    ports,
    *,
    http,
    snap,
    port_snapshot,
    by_pid,
    omlx_auth_ports,
    served_cache,
):
    """Claim a listening process by port + /v1/models path, updating pid."""
    for port in ports:
        if not isinstance(port, int) or not (0 < port < 65536):
            continue
        if omlx_auth_ports.get(port, False):
            continue
        if port not in served_cache:
            served_cache[port] = served_model_ids(http, port)
        served_id = next(
            (
                sid
                for sid in served_cache[port]
                if asset_matches_served_id(sid, asset, spec)
            ),
            None,
        )
        if served_id is None:
            continue
        pids = []
        for raw in port_snapshot.port_pids(port, snap) or []:
            try:
                pid = int(raw)
            except (TypeError, ValueError):
                continue
            if pid > 0 and pid not in pids:
                pids.append(pid)
        if not pids:
            continue
        proc = next(
            (
                by_pid[pid]
                for pid in pids
                if pid in by_pid and by_pid[pid].get("engine") != "omlx"
            ),
            None,
        )
        if proc is None:
            proc = next((by_pid[pid] for pid in pids if pid in by_pid), None)
        pid = proc["pid"] if proc is not None else pids[0]
        running = dict(proc or {})
        running.update(
            {
                "pid": int(pid),
                "port": str(port),
                "role": "main",
                "model": running.get("model") or served_id,
            }
        )
        if not running.get("engine") and asset.get("expected_engine"):
            running["engine"] = asset.get("expected_engine")
        return running
    return None


def runtime_cache_needs_probe(snapshot, assets, rt) -> bool:
    """Whether cached runtime rows are missing, empty, or out of sync."""
    if not assets:
        return False
    if not rt or any(name not in rt for name in assets):
        return True
    try:
        procs = snapshot.processes()
    except Exception:  # noqa: BLE001 probe failure retries through the gated probe
        return True
    proc_by_pid = {
        proc.get("pid"): proc for proc in procs if proc.get("pid") is not None
    }
    proc_path_keys = set()
    for proc in procs:
        proc_path_keys.update(model_path_keys(proc.get("model")))
    omlx_ports = _running_omlx_ports(snapshot, procs)
    for name, asset in assets.items():
        row = rt.get(name) or {}
        if row.get("state") in ("unknown", "checking"):
            return True
        pid = row.get("pid")
        if pid is not None:
            proc = proc_by_pid.get(pid)
            # A shared engine loads and drops models without its process changing.
            if proc is None or proc.get("engine") == "omlx":
                return True
            asset_keys = set(model_path_keys(asset.get("path")))
            proc_keys = set(model_path_keys(proc.get("model")))
            if asset_keys and proc_keys and not (asset_keys & proc_keys):
                return True
            continue
        if set(model_path_keys(asset.get("path"))) & proc_path_keys:
            return True
        # Only a running omlx knows which models it holds, regardless of registered port.
        if omlx_ports and asset.get("format") != "GGUF" and _checked_long_ago(row):
            return True
    return False


def _checked_long_ago(row) -> bool:
    updated_at = row.get("updated_at")
    if updated_at is None:
        return True
    return not 0 <= time.time() - updated_at < _OMLX_ROW_TTL_S


def _valid_port(raw) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        port = int(raw)
    except (TypeError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def _running_omlx_ports(snapshot, procs) -> set[int]:
    omlx_pids = set()
    ports: set[int] = set()
    for proc in procs:
        if proc.get("engine") != "omlx" or proc.get("pid") is None:
            continue
        omlx_pids.add(proc["pid"])
        port = _valid_port(proc.get("port"))
        if port is not None:
            ports.add(port)
    if not omlx_pids:
        return ports
    try:
        snap = snapshot.tcp_snapshot()
    except Exception:  # noqa: BLE001 bind failures retry through the gated probe
        return ports
    listen = (snap or {}).get("listen") or {}
    for port_str, pids in listen.items():
        if not str(port_str).isdigit():
            continue
        if any(pid in omlx_pids for pid in (pids or [])):
            ports.add(int(port_str))
    return ports


def model_state(downloading, running, listening):
    if downloading:
        return "downloading"
    if not running:
        return "stopped"
    if running.get("checking"):
        return "checking"
    if running.get("unclear"):
        return "unknown"
    if listening is False:
        return "loading"
    if running.get("role") == "draft":
        return "referenced"
    return "running"


def read_cached_snapshot(
    db,
    fallback_lock,
    fallback_assets,
    fallback_runtime,
    fallback_meta,
    failure=None,
):
    err_override = Message("scan.failed", detail=redact_line(failure)) if failure else None
    if db.available():
        assets = db.get_assets() or {}
        rt = db.get_model_runtime() or {}
        scanned = [a.get("scanned_at") for a in assets.values() if a.get("scanned_at")]
        meta = {
            "count": len(assets),
            "rescanned": 0,
            "error": err_override,
            "scanned_at": max(scanned) if scanned else None,
        }
        return assets, rt, meta, "db"
    with fallback_lock:
        assets = dict(fallback_assets or {})
        rt = dict(fallback_runtime or {})
        meta = dict(
            fallback_meta
            or {
                "count": len(assets),
                "rescanned": 0,
                "error": err_override,
                "scanned_at": None,
            }
        )
        if err_override is not None:
            meta["error"] = err_override
    return assets, rt, meta, "live"


def latest_tests_safe(db, names):
    fn = getattr(db, "latest_tests_by_models", None)
    if not callable(fn) or not names:
        return {}
    try:
        return fn(names) or {}
    except Exception:  # noqa: BLE001
        return {}
