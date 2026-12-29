"""The model catalog as pages, the command line and the host read it."""

from __future__ import annotations

import logging
import threading

from ..adapters.platform_control import PlatformUnavailableError
from ..adapters.process_ledger import (
    LedgerDamagedError,
    ProcessTableError,
    process_group,
)
from .port_sharing import describe_ports
from .refresh_gate import RefreshGate

_LOG = logging.getLogger("local_llm.catalog")
_DETAIL_AUDIT_ROWS = 5


class CatalogService:
    def __init__(self, *, runtime, usage, snapshot, store, serve, platform, service_rows, ledger, operations=None):
        self._ledger = ledger
        self._runtime = runtime
        self._usage = usage
        self._snapshot = snapshot
        self._store = store
        self._serve = serve
        self._platform = platform
        self._service_rows = service_rows
        self._operations = operations
        self._list_gate = RefreshGate("models", min_interval_s=2.0, timeout_s=25.0)
        self._detail_gates: dict[str, RefreshGate] = {}
        self._detail_lock = threading.Lock()

    def _active_model_ops(self) -> dict[str, dict]:
        if self._operations is None:
            return {}
        try:
            rows = self._operations.recent(active=True, limit=100)
        except Exception as exc:  # noqa: BLE001 degrade to runtime state when ops store is unavailable
            _LOG.warning("active operation lookup failed: %s", type(exc).__name__)
            return {}
        active: dict[str, dict] = {}
        for row in rows:
            kind = row.get("kind")
            state = row.get("state")
            subject = row.get("subject")
            if kind not in ("model_start", "model_stop") or state not in ("queued", "running"):
                continue
            if not isinstance(subject, str) or not subject:
                continue
            active.setdefault(
                subject,
                {
                    "operation_id": row.get("operation_id"),
                    "kind": kind,
                    "state": state,
                    "created_at": row.get("created_at"),
                    "started_at": row.get("started_at"),
                },
            )
        return active

    @staticmethod
    def _overlay_active_operation(row: dict, active_ops: dict[str, dict]) -> None:
        cfg = row.get("config")
        op = active_ops.get(cfg) if isinstance(cfg, str) and cfg else None
        row["active_operation"] = op
        if op is not None and op["kind"] == "model_start" and row.get("state") in ("stopped", "unknown"):
            row["state"] = "loading"

    def models(self, *, refresh: bool) -> dict:
        if refresh:
            document = self._refreshed(self._list_gate, lambda: self._runtime.api_models(refresh=True))
            document = document or self._runtime.api_models(refresh=False)
        else:
            document = self._runtime.api_models(refresh=False, probe_missing=True)
        active_ops = self._active_model_ops()
        blocks = self._ports(document["models"])
        for row in document["models"]:
            row["service"] = blocks[row["name"]]
            self._overlay_active_operation(row, active_ops)
        document["unowned_models"] = self._unowned(document["models"])
        return document

    def _unowned(self, rows: list[dict]) -> list[dict]:
        """Running models the plugin will not stop, because it cannot prove it started them."""
        running = [row for row in rows if row.get("running")]
        if not running:
            return []
        try:
            groups = {entry.pid for entry in self._ledger.verified()}
        except (LedgerDamagedError, ProcessTableError):
            groups = set()
        return [
            {"name": row["name"], "pid": row["running"]["pid"], "port": row["running"].get("port")}
            for row in running
            if row["running"].get("pid") and process_group(row["running"]["pid"]) not in groups
        ]

    def live_rows(self) -> list[dict]:
        """Look at the processes now, then return every model with who shares its port."""
        runtime = self._runtime.refresh_runtime()
        rows = self._runtime.api_models(refresh=False)["models"]
        blocks = self._ports(rows)
        for row in rows:
            row["service"] = blocks[row["name"]]
            row["process_started_at"] = (runtime.get(row["name"]) or {}).get("started_at")
        return rows

    def on_port(self, rows: list[dict], port: int) -> tuple[list[dict], bool]:
        """The models on one port, and whether that is all of them; *rows* have to be fresh."""
        asked = {"name": "", "running": None, "port": port}
        block = self._ports([*rows, asked])[""]
        # A shared engine that answered and has nothing loaded is not a silent one.
        unclear = any(row.get("state") in ("unknown", "checking") and row.get("port") == port for row in rows)
        answered = block["shared_process"] is True and not unclear
        return block["other_models"], block["shared"] is not None or answered

    def after_action(self) -> int | None:
        """Refresh stored state after a start or stop; return when it was taken."""
        self._list_gate.invalidate()
        stamps = [row["updated_at"] for row in self._runtime.refresh_runtime().values() if row.get("updated_at")]
        self._usage.sample()
        return max(stamps, default=None)

    def detail(self, name: str, *, refresh: bool) -> dict | None:
        detail = None
        if refresh:
            with self._detail_lock:
                gate = self._detail_gates.setdefault(
                    name, RefreshGate("model-detail", min_interval_s=2.0, timeout_s=15.0)
                )
            detail = self._refreshed(gate, lambda: self._runtime.api_model_detail(name, refresh=True))
        if detail is None:
            detail = self._runtime.api_model_detail(name, refresh=False, probe_missing=not refresh)
        if detail is None:
            return None
        detail["service"] = self._service_of(name)
        detail["trust_remote_code_audit"] = self._audit_summary(name)
        self._overlay_active_operation(detail, self._active_model_ops())
        return detail

    def services(self) -> list[dict]:
        rows = self._service_rows()
        by_config = {row.get("config"): row for row in self._runtime.api_models(refresh=False)["models"]}
        blocks = self._ports(list(by_config.values()))
        for row in rows:
            model = by_config.get(row["name"])
            row["service"] = blocks.get(model["name"]) if model else None
        return rows

    def endpoints(self, gateway: dict) -> dict:
        """What an agent launch needs: the gateway state and every name a model answers to."""
        rows = self._runtime.api_models(refresh=False).get("models") or []
        specs = self._serve.specs()
        ids: dict[str, None] = {}
        for row in rows:
            for key in (row.get("name"), row.get("config"), (specs.get(row.get("config")) or {}).get("model_id")):
                if key:
                    ids[key] = None
        for config, spec in specs.items():
            for key in (config, spec.get("model_id")):
                if key:
                    ids[key] = None
        names = dict.fromkeys(row.get("name") or row.get("config") for row in rows)
        return {**gateway, "gateway_models": [n for n in names or specs if n], "local_model_ids": list(ids)}

    def summary(self, *, start_ms: int | None, end_ms: int | None) -> dict:
        """History counts and usage for the host's own overview."""
        return {
            "available": self._store.available(),
            "history_rows": self._store.history_table_rows(start_ms=start_ms, end_ms=end_ms),
            "running_sessions": self._store.running_sessions(),
            "last_test": self._store.last_test_result(),
            "usage": self._store.model_usage(),
        }

    def _refreshed(self, gate: RefreshGate, read):
        def fresh():
            result = read()
            self._usage.sample()
            return result

        try:
            return gate.run(fresh)
        except Exception as exc:  # noqa: BLE001 a failed refresh falls back to stored state
            _LOG.warning("refresh failed: %s", type(exc).__name__)
            return None

    def _service_of(self, name: str) -> dict | None:
        return self._ports(self._runtime.api_models(refresh=False)["models"]).get(name)

    def _ports(self, models: list[dict]) -> dict[str, dict]:
        return describe_ports(models, self._snapshot.tcp_snapshot(), self._snapshot.processes())

    def _audit_summary(self, name: str) -> dict:
        try:
            records = self._platform.trust_records(model_name=name, limit=_DETAIL_AUDIT_ROWS)
        except PlatformUnavailableError:
            return {"available": False, "count": 0, "last_event": None}
        return {"available": True, "count": len(records), "last_event": records[0] if records else None}
