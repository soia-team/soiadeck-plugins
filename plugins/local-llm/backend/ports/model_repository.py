from __future__ import annotations

from typing import Protocol


class ModelRepositoryPort(Protocol):
    def available(self) -> bool: ...

    def get_assets(self, names=None) -> dict: ...

    def assets_stale(self, name, dir_mtime, path=None, scan_version=None) -> bool: ...

    def upsert_assets(self, rows) -> None: ...

    def prune_assets(self, names) -> None: ...

    def upsert_model_runtime(self, rows) -> None: ...

    def upsert_runtime_if_changed(self, rows) -> bool: ...

    def prune_model_runtime(self, names) -> None: ...

    def get_model_runtime(self, names=None) -> dict: ...

    def record_model_test(self, ts, config, result, model=None) -> None: ...

    def last_test_result(self): ...

    def latest_tests_by_models(self, names) -> dict: ...

    def get_trust_remote_code_map(self) -> dict:
        """Read per-model trust_remote_code opt-in map keyed by canonical path."""
        ...

    def set_trust_remote_code(
        self,
        canonical_path: str,
        *,
        name: str,
        enabled: bool,
        code_digest: str | None = None,
    ) -> dict:
        """Persist explicit single-model trust_remote_code opt-in or revocation."""
        ...

    def snapshot_trust_remote_code(self, canonical_path: str) -> dict | None:
        """Read exact persisted trust_remote_code entry before mutation."""
        ...

    def restore_trust_remote_code(
        self, canonical_path: str, entry: dict | None
    ) -> dict:
        """Restore exact persisted trust_remote_code state during rollback."""
        ...
