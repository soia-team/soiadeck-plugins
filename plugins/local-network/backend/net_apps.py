"""Per-application traffic attribution via macOS nettop and ps (pure stdlib)."""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import threading
import time
from typing import Any

from .command_runner import CommandRunner
from .geoip import GeoIpLookup

_LOG = logging.getLogger("local_network.apps")

DEFAULT_PROXY_CIDRS = ("198.18.0.0/15",)
LINKS = ("wan", "proxy", "local", "lan", "other")
CN_ISO = ("cn",)
MAX_APPS = 40

NETTOP_CMD = (
    "/usr/bin/nettop",
    "-L",
    "1",
    "-x",
    "-n",
    "-t",
    "external",
    "-t",
    "loopback",
    "-J",
    "interface,state,bytes_in,bytes_out",
)
PS_CMD = ("/bin/ps", "-axo", "pid=,comm=")

_PROC_RE = re.compile(r"^(.*)\.(\d+)$")
_CONN_PREFIX = ("tcp4 ", "tcp6 ", "udp4 ", "udp6 ")

NET_APPS_LEGEND: dict[str, dict[str, str]] = {
    "wan": {"label": "WAN", "desc": "Public remote address leaving this host."},
    "proxy": {
        "label": "Proxy",
        "desc": "Proxy TUN fake-IP range (default 198.18.0.0/15); excluded from WAN total to avoid double counting.",
    },
    "local": {"label": "Loopback", "desc": "Loopback traffic (127.0.0.1 / ::1)."},
    "lan": {"label": "LAN", "desc": "Private, link-local, or CGNAT address."},
    "other": {"label": "Other", "desc": "Unconnected UDP sockets without a remote peer."},
}

NET_APPS_REGION_LEGEND: dict[str, dict[str, str]] = {
    "cn": {"label": "CN", "desc": "Remote IP registered in CN."},
    "ov": {"label": "Global", "desc": "Remote IP registered outside CN."},
    "unknown": {"label": "Unknown", "desc": "No GeoIP database or lookup miss."},
}

GEO_NOTE_READY = (
    "Region buckets use a local GeoLite2 MMDB file (read-only, never downloaded). "
    "Proxy egress, CDN anycast, and database staleness affect IP geolocation."
)
GEO_NOTE_MISSING = (
    "No local GeoLite2 .mmdb file found. Configure geoip_mmdb_path in plugin settings "
    "to enable optional country attribution."
)


def _parse_proxy_cidrs(
    raw: str | list[str] | tuple[str, ...] | None,
) -> tuple[tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...], tuple[str, ...]]:
    if raw is None:
        items: list[str] = list(DEFAULT_PROXY_CIDRS)
    elif isinstance(raw, str):
        items = [part for part in raw.split(",") if part.strip()] or list(DEFAULT_PROXY_CIDRS)
    else:
        items = [str(part) for part in raw if str(part).strip()] or list(DEFAULT_PROXY_CIDRS)
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    labels: list[str] = []
    for item in items:
        text = item.strip()
        try:
            net = ipaddress.ip_network(text, strict=False)
        except ValueError:
            _LOG.warning("local_network.apps.invalid_proxy_cidr value=%s", text)
            continue
        nets.append(net)
        labels.append(str(net))
    if not nets:
        fallback = ipaddress.ip_network(DEFAULT_PROXY_CIDRS[0], strict=False)
        return (fallback,), (str(fallback),)
    return tuple(nets), tuple(labels)


def _today_key(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now or time.time()))


def _day_start(day: str) -> int:
    return int(time.mktime(time.strptime(day, "%Y-%m-%d")))


def _remote_of(sock: str) -> str | None:
    if "<->" not in sock:
        return None
    right = sock.split("<->", 1)[1].strip()
    if not right or right.startswith("*"):
        return None
    proto = sock.split(" ", 1)[0]
    host = right.rsplit(":", 1)[0] if proto.endswith("4") else right.rsplit(".", 1)[0]
    return host.split("%", 1)[0] or None


def _app_of(proc: str, path: str | None) -> str:
    if path:
        parts = path.split("/")
        for seg in parts:
            if seg.lower().endswith(".app"):
                return seg[:-4]
        if parts[-1]:
            return parts[-1]
    return proc


def _region_bucket(iso: str) -> str:
    if not iso:
        return "unknown"
    return "cn" if iso in CN_ISO else "ov"


class NetAppsTracker:
    """Tracks daily per-application traffic deltas in memory with restore support."""

    def __init__(self, runner: CommandRunner, geoip: GeoIpLookup) -> None:
        self._runner = runner
        self._geoip = geoip
        self._lock = threading.Lock()
        self._proxy_nets, self._proxy_cidrs = _parse_proxy_cidrs(None)
        self._prev: dict[tuple[str, int], dict[tuple[str, str], tuple[int, int]]] = {}
        self._today: dict[str, dict[str, Any]] = {}
        self._day: str | None = None
        self._iso_names: dict[str, str] = {}
        self._stat: dict[str, Any] = {
            "samples": 0,
            "started_at": None,
            "last_at": None,
            "last_cost_ms": None,
            "error": "local-network.apps_sampling_pending",
            "restored": False,
        }

    def configure_proxy_cidrs(self, raw: str | list[str] | tuple[str, ...] | None) -> list[str]:
        nets, labels = _parse_proxy_cidrs(raw)
        with self._lock:
            self._proxy_nets = nets
            self._proxy_cidrs = labels
        return list(labels)

    def _classify(
        self,
        sock: str,
        *,
        proxy_nets: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...] | None = None,
        iso_names: dict[str, str] | None = None,
    ) -> tuple[str, str]:
        host = _remote_of(sock)
        if host is None:
            return "other", ""
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            return "other", ""
        if ip.is_loopback:
            return "local", ""
        if proxy_nets is None:
            with self._lock:
                proxy_nets = self._proxy_nets
        # Check proxy fake-IP ranges before is_private because RFC2544 is marked private.
        for net in proxy_nets:
            if ip.version == net.version and ip in net:
                return "proxy", ""
        if (
            ip.is_private
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return "lan", ""
        iso, name = self._geoip.country(host)
        if not iso:
            return "wan", ""
        iso_low = iso.lower()
        if name:
            if iso_names is not None:
                iso_names.setdefault(iso_low, name)
            else:
                with self._lock:
                    self._iso_names.setdefault(iso_low, name)
        return "wan", iso_low

    def _proc_paths(self) -> dict[int, str]:
        out: dict[int, str] = {}
        rc, text = self._runner.run_rc(PS_CMD, timeout=8.0)
        if rc != 0:
            return out
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            pid, _, path = stripped.partition(" ")
            if pid.isdigit() and path:
                out[int(pid)] = path.strip()
        return out

    def _sample(self) -> dict[tuple[str, int], dict[str, Any]]:
        rc, text = self._runner.run_rc(NETTOP_CMD, timeout=12.0)
        if rc != 0:
            raise RuntimeError(f"nettop exit {rc}")
        with self._lock:
            proxy_nets = self._proxy_nets
        discovered_iso_names: dict[str, str] = {}
        procs: dict[tuple[str, int], dict[str, Any]] = {}
        wild: dict[tuple[tuple[str, int], str], list[int]] = {}
        cur: tuple[str, int] | None = None
        for line in text.splitlines():
            if not line or line.startswith(","):
                continue
            fields = line.rsplit(",", 5)
            if len(fields) < 6:
                continue
            head, iface, _state, bin_s, bout_s = fields[0], fields[1], fields[2], fields[3], fields[4]
            if not head.startswith(_CONN_PREFIX):
                match = _PROC_RE.match(head)
                cur = (match.group(1), int(match.group(2))) if match else None
                if cur and cur not in procs:
                    procs[cur] = {"path": None, "links": {}, "ifaces": set()}
                continue
            if cur is None:
                continue
            try:
                bi, bo = int(bin_s or 0), int(bout_s or 0)
            except ValueError:
                continue
            if bi <= 0 and bo <= 0:
                continue
            link, region = self._classify(head, proxy_nets=proxy_nets, iso_names=discovered_iso_names)
            if link == "other":
                # Wildcard UDP sockets repeat identically per interface; take max to avoid overcounting.
                slot = wild.setdefault((cur, head), [0, 0])
                slot[0] = max(slot[0], bi)
                slot[1] = max(slot[1], bo)
                continue
            acc = procs[cur]["links"].setdefault((link, region), [0, 0])
            acc[0] += bi
            acc[1] += bo
            if link == "wan" and iface:
                procs[cur]["ifaces"].add(iface)
        for (key, _sock), (bi, bo) in wild.items():
            acc = procs[key]["links"].setdefault(("other", ""), [0, 0])
            acc[0] += bi
            acc[1] += bo
        if discovered_iso_names:
            with self._lock:
                for iso_code, label in discovered_iso_names.items():
                    self._iso_names.setdefault(iso_code, label)
        paths = self._proc_paths()
        for (_proc, pid), entry in procs.items():
            entry["path"] = paths.get(pid)
        return procs

    def restore(self, rows: list[dict[str, Any]]) -> int:
        day = _today_key()
        with self._lock:
            if self._stat["restored"] or self._today:
                return 0
            count = 0
            for row in rows:
                if row.get("day") != day:
                    continue
                app = str(row.get("app") or "?")
                bucket = self._today.setdefault(app, {"links": {}, "ifaces": set(), "product": row.get("product")})
                key = (str(row.get("link") or "other"), str(row.get("region") or ""))
                acc = bucket["links"].setdefault(key, [0, 0])
                acc[0] += int(row.get("bytes_in") or 0)
                acc[1] += int(row.get("bytes_out") or 0)
                for iface in str(row.get("ifaces") or "").split(","):
                    if iface:
                        bucket["ifaces"].add(iface)
                count += 1
            self._day = day
            self._stat["restored"] = True
            return count

    def tick(self, now: float | None = None) -> list[dict[str, Any]]:
        ts = now or time.time()
        started = time.monotonic()
        try:
            current = self._sample()
        except Exception as exc:  # noqa: BLE001
            _LOG.warning("local_network.apps.collection_failed error_type=%s", type(exc).__name__)
            with self._lock:
                self._stat["error"] = "local-network.apps_collection_failed"
                self._stat["last_at"] = ts
            return []

        day = _today_key(ts)
        changed: dict[tuple[str, str, str], list[int]] = {}
        with self._lock:
            if self._day != day:
                self._today.clear()
                self._day = day
            for key, entry in current.items():
                app = _app_of(key[0], entry["path"])
                prev_links = self._prev.get(key)
                for lk, (bi, bo) in entry["links"].items():
                    # First sighting establishes a baseline to avoid attributing historical bytes.
                    pbi, pbo = prev_links.get(lk, (0, 0)) if prev_links is not None else (bi, bo)
                    d_in, d_out = max(0, bi - pbi), max(0, bo - pbo)
                    if d_in <= 0 and d_out <= 0:
                        continue
                    bucket = self._today.setdefault(app, {"links": {}, "ifaces": set(), "product": None})
                    acc = bucket["links"].setdefault(lk, [0, 0])
                    acc[0] += d_in
                    acc[1] += d_out
                    bucket["ifaces"] |= entry["ifaces"]
                    agg = changed.setdefault((app, lk[0], lk[1]), [0, 0])
                    agg[0] += d_in
                    agg[1] += d_out
            self._prev = {
                k: {lk: (int(v[0]), int(v[1])) for lk, v in entry["links"].items()}
                for k, entry in current.items()
            }
            self._stat["samples"] += 1
            self._stat["last_at"] = ts
            self._stat["last_cost_ms"] = round((time.monotonic() - started) * 1000)
            self._stat["error"] = None
            if self._stat["started_at"] is None:
                self._stat["started_at"] = ts
            return [
                {
                    "day": day,
                    "ts": _day_start(day),
                    "app": app,
                    "link": link,
                    "region": region,
                    "product": None,
                    "bytes_in": delta[0],
                    "bytes_out": delta[1],
                    "ifaces": ",".join(sorted(self._today.get(app, {}).get("ifaces") or ())),
                }
                for (app, link, region), delta in changed.items()
            ]

    def snapshot(self) -> dict[str, Any]:
        geo_status = self._geoip.status()
        with self._lock:
            day = self._day or _today_key()
            apps: list[dict[str, Any]] = []
            iso_all: dict[str, int] = {}
            for app, bucket in self._today.items():
                links = bucket["links"]
                row: dict[str, Any] = {
                    "app": app,
                    "product": bucket.get("product"),
                    "ifaces": sorted(bucket.get("ifaces") or ()),
                }
                for link in LINKS:
                    bi = bo = 0
                    for (lk, _rg), val in links.items():
                        if lk == link:
                            bi += val[0]
                            bo += val[1]
                    row[f"{link}_in"] = bi
                    row[f"{link}_out"] = bo
                reg = {"cn": 0, "ov": 0, "unknown": 0}
                per_iso: dict[str, int] = {}
                for (lk, iso), val in links.items():
                    if lk != "wan":
                        continue
                    total = val[0] + val[1]
                    reg[_region_bucket(iso)] += total
                    if iso:
                        per_iso[iso] = per_iso.get(iso, 0) + total
                        iso_all[iso] = iso_all.get(iso, 0) + total
                row["cn_total"] = reg["cn"]
                row["ov_total"] = reg["ov"]
                row["region_unknown"] = reg["unknown"]
                row["regions"] = [
                    {"iso": k, "name": self._iso_names.get(k) or k.upper(), "bytes": v}
                    for k, v in sorted(per_iso.items(), key=lambda kv: -kv[1])[:6]
                ]
                row["wan_total"] = row["wan_in"] + row["wan_out"]
                row["proxy_total"] = row["proxy_in"] + row["proxy_out"]
                row["local_total"] = row["local_in"] + row["local_out"]
                row["link"] = max(LINKS, key=lambda k: row[f"{k}_in"] + row[f"{k}_out"])
                apps.append(row)
            apps.sort(
                key=lambda r: (r["wan_total"] + r["proxy_total"], r["wan_total"], r["local_total"]),
                reverse=True,
            )
            region_totals = {"cn": 0, "ov": 0, "unknown": 0}
            totals = {k: {"bytes_in": 0, "bytes_out": 0, "apps": 0} for k in LINKS}
            ifaces: dict[str, int] = {}
            for row in apps:
                region_totals["cn"] += row["cn_total"]
                region_totals["ov"] += row["ov_total"]
                region_totals["unknown"] += row["region_unknown"]
                for k in LINKS:
                    if row[f"{k}_in"] or row[f"{k}_out"]:
                        totals[k]["bytes_in"] += row[f"{k}_in"]
                        totals[k]["bytes_out"] += row[f"{k}_out"]
                        totals[k]["apps"] += 1
                for iface in row["ifaces"]:
                    ifaces[iface] = ifaces.get(iface, 0) + row["wan_total"]
            wan_total = totals["wan"]["bytes_in"] + totals["wan"]["bytes_out"]
            proxy_total = totals["proxy"]["bytes_in"] + totals["proxy"]["bytes_out"]
            for row in apps:
                row["share"] = round(row["wan_total"] / wan_total, 4) if wan_total else 0.0
            geo_note = GEO_NOTE_READY if geo_status.get("ready") else GEO_NOTE_MISSING
            return {
                "day": day,
                "since": _day_start(day),
                "samples": self._stat["samples"],
                "started_at": self._stat["started_at"],
                "last_at": self._stat["last_at"],
                "last_cost_ms": self._stat["last_cost_ms"],
                "error": self._stat["error"],
                "restored": self._stat["restored"],
                "totals": totals,
                "region_totals": region_totals,
                "regions": [
                    {"iso": k, "name": self._iso_names.get(k) or k.upper(), "bytes": v}
                    for k, v in sorted(iso_all.items(), key=lambda kv: -kv[1])[:12]
                ],
                "geoip": geo_status,
                "wan_total": wan_total,
                "proxy_total": proxy_total,
                "proxy_cidrs": list(self._proxy_cidrs),
                "ifaces": [
                    {"iface": k, "wan_bytes": v}
                    for k, v in sorted(ifaces.items(), key=lambda kv: -kv[1])
                ],
                "apps": apps[:MAX_APPS],
                "app_count": len(apps),
                "truncated": max(0, len(apps) - MAX_APPS),
                "interval": 15,
                "legend": NET_APPS_LEGEND,
                "region_legend": NET_APPS_REGION_LEGEND,
                "geo_note": geo_note,
                "geo_note_code": "ready" if geo_status.get("ready") else "missing",
                "db": True,
            }
