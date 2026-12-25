"""Read-only oMLX state probing via /v1/models/status."""

from __future__ import annotations

import logging
import os
import time

from ..runtime_context import expand_user

_LOG = logging.getLogger("local_llm.runtime.omlx_probe")

_STATE_RANK = {"unknown": 0, "checking": 1, "loading": 2, "running": 3}
HOLD_S = 30.0
_PROBE_TIMEOUT_S = 3.0
_TIMEOUT = object()
_UNCLEAR = {"pid": None, "unclear": True}
_CHECKING = {"pid": None, "checking": True}
# port -> ((pid, started_at), states, monotonic time of the answer)
_confirmed: dict[int, tuple[tuple[int, int], dict[str, str], float]] = {}


def _norm(path: str | None) -> str | None:
    return os.path.normpath(expand_user(path)) if path else None


def probe_omlx_port(http, port: int) -> dict[str, str] | object | None:
    """Return loaded/loading models keyed by id, path and folder name.

    Returns ``_TIMEOUT`` on request timeout and ``None`` when the server does not
    support ``/v1/models/status`` or replies with an unusable payload.
    """
    url = f"http://127.0.0.1:{port}/v1/models/status"
    detail_fn = getattr(http, "probe_json_detail", None)
    if callable(detail_fn):
        status_code, status_doc, error_kind = detail_fn(url, timeout=_PROBE_TIMEOUT_S)
        if error_kind == "timeout":
            _LOG.debug("omlx_probe_timeout port=%s timeout_s=%.1f", port, _PROBE_TIMEOUT_S)
            return _TIMEOUT
    else:
        probe_fn = getattr(http, "probe_json", None)
        if probe_fn is None:
            return None
        status_code, status_doc = probe_fn(url, timeout=_PROBE_TIMEOUT_S)
    if not (
        status_code == 200
        and isinstance(status_doc, dict)
        and isinstance(status_doc.get("models"), list)
    ):
        _LOG.debug("omlx_probe_unavailable port=%s status=%s", port, status_code)
        return None

    states: dict[str, str] = {}

    def record(key: str | None, state: str) -> None:
        if not key:
            return
        prev = states.get(key)
        if prev is None or _STATE_RANK[state] > _STATE_RANK[prev]:
            states[key] = state

    for entry in status_doc["models"]:
        if not isinstance(entry, dict):
            continue
        if entry.get("is_loading"):
            st = "loading"
        elif entry.get("loaded") is True:
            st = "running"
        else:
            continue
        mpath = entry.get("model_path") or entry.get("source_path")
        record(entry.get("id"), st)
        if mpath:
            record(_norm(mpath), st)
            record(os.path.basename(str(mpath)), st)
    return states


def _asset_keys(asset: dict) -> list[str]:
    path = asset.get("path")
    return [k for k in (_norm(path), os.path.basename(path or ""), asset.get("name")) if k]


def _port_states(http, port: int, owner: dict, port_snapshot, assets: dict) -> dict[str, str]:
    """States of one port; a recent answer of the same process outlives a missed probe."""
    pid = owner["pid"]
    started = (port_snapshot.proc_stats([pid]).get(pid) or {}).get("started_at")
    states = probe_omlx_port(http, port)
    if isinstance(states, dict):
        if started is not None:
            _confirmed[port] = ((pid, started), states, time.monotonic())
        return states
    fallback = "checking" if states is _TIMEOUT else "unknown"
    identity, previous, at = _confirmed.get(port) or (None, {}, 0.0)
    if identity != (pid, started):
        previous = {}
    states = dict(previous) if time.monotonic() - at <= HOLD_S else {}
    for asset in assets.values():
        keys = _asset_keys(asset)
        if str(asset.get("port") or "") == str(port) and not any(k in states for k in keys):
            states.update(dict.fromkeys(keys, fallback))
    for key in previous:
        states.setdefault(key, fallback)
    return states


def collect_omlx_state(
    *, assets: dict, procs: list[dict], snap: dict, by_pid: dict, port_snapshot, http
) -> tuple[dict[str, tuple[dict, str]], dict[int, bool]]:
    """Map active oMLX model identifiers to (proc_info, state) across listening ports.

    The second result marks the ports an oMLX process holds: what runs there is never
    guessed from a model list.
    """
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
    omlx_ports: dict[int, bool] = {}
    for port in sorted(candidate_ports):
        port_pids = port_snapshot.port_pids(port, snap)
        owner = None
        for pid in port_pids:
            cand = by_pid.get(pid)
            if cand is not None and cand.get("engine") == "omlx":
                owner = cand
                break
        if owner is None and port in configured_omlx_ports and port_pids:
            # Another engine listening on a port configured for oMLX is not asked.
            if not any(pid in by_pid for pid in port_pids):
                owner = {"pid": port_pids[0], "engine": "omlx", "port": str(port)}
        if owner is None:
            continue
        omlx_ports[port] = True
        states = _port_states(http, port, owner, port_snapshot, assets)
        proc_info = {**owner, "port": str(port), "role": "main"}
        for key, st in states.items():
            holder = _UNCLEAR if st == "unknown" else _CHECKING if st == "checking" else proc_info
            prev = active_matches.get(key)
            if prev is None or _STATE_RANK[st] > _STATE_RANK[prev[1]]:
                active_matches[key] = (holder, st)
    return active_matches, omlx_ports
