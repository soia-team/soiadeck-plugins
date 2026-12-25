"""Record what running models use; it only samples when a user action asks for fresh state."""

from __future__ import annotations

import logging
import time

from .refresh_gate import RefreshGate

_LOG = logging.getLogger("local_llm.usage")


class UsageService:
    def __init__(self, *, snapshot, store, serve, model_key):
        self._snapshot = snapshot
        self._store = store
        self._serve = serve
        self._model_key = model_key
        self._gate = RefreshGate("model-usage", min_interval_s=2.0, timeout_s=10.0)

    def sample(self) -> None:
        try:
            self._gate.run(self._sample)
        except Exception as exc:  # noqa: BLE001 history is best effort and never fails the request
            _LOG.warning("usage sample failed: %s", type(exc).__name__)

    def _sample(self) -> dict:
        now = int(time.time())
        processes = self._snapshot.processes()
        stats = self._snapshot.proc_stats([item["pid"] for item in processes])
        samples, live = [], []
        for item in processes:
            name = self._model_key(item.get("model"))
            if not name:
                continue
            used = stats.get(item["pid"]) or {}
            samples.append(
                {"model": name, "pid": item["pid"], "rss_mb": used.get("rss_mb"), "cpu_pct": used.get("cpu_pct")}
            )
            live.append(
                {
                    "model": name,
                    "config": self._serve.config_for_model(item.get("model")),
                    "port": int(item["port"]) if item.get("port") else None,
                    "engine": item.get("engine"),
                    "pid": item["pid"],
                    "started_at": used.get("started_at"),
                    "rss_mb": used.get("rss_mb"),
                }
            )
        self._store.record_model_samples(now, samples)
        self._store.sync_model_sessions(now, live)
        return {"samples": len(samples)}
