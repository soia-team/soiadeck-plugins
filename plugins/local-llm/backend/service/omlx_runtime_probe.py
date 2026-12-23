"""Read-only multi-runtime oMLX state probing via /v1/models/status and /v1/models."""

from __future__ import annotations

import logging
import os

from ..runtime_context import expand_user


_LOG = logging.getLogger("local_llm.runtime.omlx_probe")

_STATE_RANK = {"stopped": 0, "loading": 1, "running": 2}


def _norm(path: str | None) -> str | None:
    return os.path.normpath(expand_user(path)) if path else None


def probe_omlx_port(http, port: int) -> tuple[dict[str, str], bool]:
    """Probe /v1/models/status or /v1/models on one listening oMLX port."""
    probe_fn = getattr(http, "probe_json", None)
    if probe_fn is None:
        return {}, False
    states: dict[str, str] = {}

    def record(key: str | None, state: str) -> None:
        if not key:
            return
        prev = states.get(key)
        if prev is None or _STATE_RANK[state] > _STATE_RANK[prev]:
            states[key] = state

    status_code, status_doc = probe_fn(
        f"http://127.0.0.1:{port}/v1/models/status", timeout=0.4
    )
    if (
        status_code == 200
        and isinstance(status_doc, dict)
        and isinstance(status_doc.get("models"), list)
    ):
        for entry in status_doc["models"]:
            if not isinstance(entry, dict):
                continue
            if entry.get("is_loading"):
                st = "loading"
            else:
                st = "running"
            mid = entry.get("id")
            mpath = entry.get("model_path") or entry.get("source_path")
            record(mid, st)
            if mpath:
                record(_norm(mpath), st)
                record(os.path.basename(str(mpath)), st)
        return states, True

    models_code, models_doc = probe_fn(
        f"http://127.0.0.1:{port}/v1/models", timeout=0.4
    )
    if (
        models_code == 200
        and isinstance(models_doc, dict)
        and isinstance(models_doc.get("data"), list)
    ):
        for entry in models_doc["data"]:
            if not isinstance(entry, dict):
                continue
            mid = entry.get("id")
            if not mid:
                continue
            record(mid, "running")
            if isinstance(mid, str) and ("/" in mid or "\\" in mid):
                record(_norm(mid), "running")
                record(os.path.basename(mid), "running")
        return states, True

    _LOG.debug("omlx_probe_unavailable port=%s status=%s", port, status_code)
    return {}, False


def collect_omlx_state(
    *, assets: dict, procs: list[dict], snap: dict, by_pid: dict, port_snapshot, http
) -> tuple[dict[str, tuple[dict, str]], dict[int, bool]]:
    """Map active oMLX model identifiers to (proc_info, state) across listening ports."""
    listen_map = (snap or {}).get("listen") or {}
    pid_ports: dict[int, list[int]] = {}
    for port_str, pids in listen_map.items():
        if not str(port_str).isdigit():
            continue
        pnum = int(port_str)
        for pid in pids or []:
            pid_ports.setdefault(pid, []).append(pnum)

    candidate_ports: set[int] = set()
    for pr in procs:
        if pr.get("engine") == "omlx" and pr.get("pid") is not None:
            candidate_ports.update(pid_ports.get(pr["pid"], ()))
            if (pr.get("port") or "").isdigit():
                candidate_ports.add(int(pr["port"]))
    configured_omlx_ports: set[int] = set()
    for item in assets.values():
        if item.get("port") and item.get("expected_engine") == "omlx":
            p = int(item["port"])
            if port_snapshot.port_listening(p, snap) is True:
                candidate_ports.add(p)
                configured_omlx_ports.add(p)

    active_matches: dict[str, tuple[dict, str]] = {}
    authoritative_ports: dict[int, bool] = {}
    for port in sorted(candidate_ports):
        port_pids = port_snapshot.port_pids(port, snap)
        owner = None
        for pid in port_pids:
            cand = by_pid.get(pid)
            if cand is not None and cand.get("engine") == "omlx":
                owner = cand
                break
        if owner is None:
            for pid in port_pids:
                if pid in by_pid:
                    owner = by_pid[pid]
                    break
        if owner is None and port in configured_omlx_ports and port_pids:
            owner = {"pid": port_pids[0], "engine": "omlx", "port": str(port)}
        if owner is None:
            continue
        states, auth = probe_omlx_port(http, port)
        authoritative_ports[port] = auth
        if not auth:
            continue
        proc_info = {**owner, "port": str(port), "role": "main"}
        for key, st in states.items():
            if _STATE_RANK[st] < _STATE_RANK["loading"]:
                continue
            prev = active_matches.get(key)
            if prev is None or _STATE_RANK[st] > _STATE_RANK[prev[1]]:
                active_matches[key] = (proc_info, st)
    return active_matches, authoritative_ports
