"""Inference processes on this machine, their usage, and an opaque identity for each."""

from __future__ import annotations

import calendar
import hashlib
import json
import re
import time
import urllib.request

from .commands import TCP, port_listening, port_pids, run

INFER_PATTERNS = ("dflash serve", "mlx_lm.server", "llama-server", "omlx-server")
_ABSENT = "none"
_MAX_ANSWER = 1 << 20
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def flag_value(tokens: list[str], *flags: str) -> str | None:
    for index, token in enumerate(tokens):
        if token in flags and index + 1 < len(tokens):
            end = index + 2
            while end < len(tokens) and not tokens[end].startswith("-"):
                end += 1
            return " ".join(tokens[index + 1 : end])
        for flag in flags:
            if token.startswith(flag + "="):
                rest = [token[len(flag) + 1 :]]
                end = index + 1
                while end < len(tokens) and not tokens[end].startswith("-"):
                    rest.append(tokens[end])
                    end += 1
                return " ".join(rest)
    return None


def _engine(command: str) -> str:
    if "dflash serve" in command:
        return "dflash"
    if "mlx_lm.server" in command:
        return "mlx_lm"
    if "llama-server" in command:
        return "llama.cpp"
    return "omlx"


def inference_processes() -> list[dict]:
    found = []
    for line in run(["ps", "axo", "pid=,command="], timeout=15).splitlines():
        if not any(pattern in line for pattern in INFER_PATTERNS):
            continue
        parts = line.strip().split(None, 1)
        if len(parts) < 2 or not parts[0].isdigit():
            continue
        tokens = parts[1].split()
        port = re.sub(r"\D", "", flag_value(tokens, "--port") or "") or None
        found.append(
            {
                "pid": int(parts[0]),
                "engine": _engine(parts[1]),
                "port": port,
                "model": flag_value(tokens, "--model", "-m"),
                "draft": flag_value(tokens, "--draft-model"),
            }
        )
    return found


def start_epoch(text: str) -> int | None:
    """Parse ``ps lstart`` output; commands run with TZ=UTC0."""
    try:
        return calendar.timegm(time.strptime(" ".join(text.split()), "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return None


def _footprint_mb(pid: int) -> float | None:
    match = re.search(
        r"phys_footprint:\s*([\d.]+)\s*([KMGT]?B)", run(["/usr/bin/footprint", "-p", str(pid)], timeout=6)
    )
    if not match:
        return None
    scale = {"B": 1 / 1048576, "KB": 1 / 1024, "MB": 1, "GB": 1024, "TB": 1048576}
    return round(float(match.group(1)) * scale[match.group(2)], 1)


def proc_stats(pids: list[int]) -> dict[int, dict]:
    if not pids:
        return {}
    out = run(["ps", "-o", "pid=,%cpu=,rss=,lstart=", "-p", ",".join(str(pid) for pid in pids)], timeout=15)
    stats: dict[int, dict] = {}
    for line in out.splitlines():
        fields = line.split(None, 3)
        if len(fields) < 4 or not fields[0].isdigit():
            continue
        try:
            cpu, rss_kb = float(fields[1]), float(fields[2])
        except ValueError:
            continue
        pid = int(fields[0])
        # Metal memory is not part of rss, so prefer the footprint when it is readable.
        stats[pid] = {
            "cpu_pct": cpu,
            "rss_mb": _footprint_mb(pid) or round(rss_kb / 1024, 1),
            "started_at": start_epoch(fields[3]),
        }
    return stats


def served_model_id(port: int) -> str | None:
    try:
        with _LOCAL_OPENER.open(f"http://127.0.0.1:{port}/v1/models", timeout=10) as reply:
            items = json.loads(reply.read(_MAX_ANSWER).decode("utf-8", "replace")).get("data") or []
        return items[0].get("id") if isinstance(items, list) and items else None
    except (OSError, ValueError, AttributeError):
        return None


class InferenceSnapshotAdapter:
    processes = staticmethod(inference_processes)
    proc_stats = staticmethod(proc_stats)
    port_listening = staticmethod(port_listening)
    port_pids = staticmethod(port_pids)
    served_model_id = staticmethod(served_model_id)

    @staticmethod
    def tcp_snapshot(force=False):
        return TCP.read(force=force)


def _fingerprint(row: dict | None) -> str | None:
    row = row or {}
    if row.get("pid") is None:
        return _ABSENT
    return None if row.get("started_at") is None else f"{row['pid']}:{row['started_at']}"


def _generation(scope: str, name: str, fingerprint: str | None) -> str | None:
    if fingerprint is None:
        return None
    return "rg1_" + hashlib.sha256(f"rg1|{scope}|{name}|{fingerprint}".encode()).hexdigest()[:16]


class RuntimeGenerationAdapter:
    """An identity that changes whenever the process behind a configuration changes."""

    @staticmethod
    def model_generation(config, row):
        return _generation("model_config", config, _fingerprint(row))

    @staticmethod
    def fleet_generation(rows_by_config):
        parts = []
        for config in sorted(rows_by_config):
            fingerprint = _fingerprint(rows_by_config[config])
            if fingerprint is None:
                return None
            if fingerprint != _ABSENT:
                parts.append(f"{config}:{fingerprint}")
        return _generation("host", "local", ";".join(parts) or _ABSENT)
