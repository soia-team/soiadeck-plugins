"""Say who else is on a model's port, because stopping or starting there affects them too."""

from __future__ import annotations

_LIVE = frozenset({"running", "loading"})


def _port(value: object) -> int | None:
    return int(value) if str(value or "").isdigit() else None


def describe_ports(models: list[dict], snap: dict, processes: list[dict]) -> dict[str, dict]:
    """Return the ``service`` block of every model, keyed by model name."""
    live = [
        (row, _port(row["running"].get("port")))
        for row in models
        if row.get("running") and row.get("state") in _LIVE
    ]
    omlx_pids = {item["pid"] for item in processes if item.get("engine") == "omlx"}
    listen = snap.get("listen") or {}
    out = {}
    for model in models:
        port = _port((model.get("running") or {}).get("port")) or _port(model.get("port"))
        out[model["name"]] = _describe(model["name"], port, live, listen, omlx_pids, bool(snap.get("error")))
    _add_shared_process(out, models, listen, omlx_pids, bool(snap.get("error")))
    return out


def _add_shared_process(blocks, models, listen, omlx_pids, unreadable: bool) -> None:
    """Say whether stopping a model ends a whole directory-serving process, and who else it could serve."""
    by_port: dict[int | None, list[dict]] = {}
    for model in models:
        by_port.setdefault(blocks[model["name"]]["port"], []).append(model)
    for port, rows in by_port.items():
        held = not unreadable and bool(set(listen.get(str(port), [])) & omlx_pids)
        # An unanswered status with nothing to carry over leaves every model on the port unknown.
        answered = any(row.get("state") in _LIVE | {"stopped"} for row in rows)
        for row in rows:
            if unreadable or (held and not answered) or (not held and row.get("state") in ("unknown", "checking")):
                shared_process = None
            else:
                shared_process = held
            blocks[row["name"]]["shared_process"] = shared_process
            blocks[row["name"]]["idle_models"] = [
                {"name": other["name"], "config": other.get("config"), "state": other["state"]}
                for other in rows
                if shared_process and other is not row and other.get("state") in ("stopped", "unknown", "checking")
            ]


def _describe(name: str, port: int | None, live, listen, omlx_pids, unreadable: bool) -> dict:
    block = {"port": port, "shared": False, "other_models": [], "unknown_process": False}
    if port is None:
        return block
    here = [row for row, used in live if used == port]
    block["other_models"] = [
        {
            "name": row["name"],
            "config": row.get("config"),
            "state": row["state"],
            "role": "draft" if row["running"].get("role") == "draft" else "main",
        }
        for row in here
        if row["name"] != name
    ]
    if unreadable:
        block["shared"] = None
        return block
    unclaimed = set(listen.get(str(port), [])) - {row["running"].get("pid") for row in here}
    # A shared engine that does not say which models it holds is a known process with unknown content.
    silent = unclaimed & omlx_pids
    block["unknown_process"] = bool(unclaimed - silent)
    block["shared"] = True if block["other_models"] else None if silent else False
    return block
