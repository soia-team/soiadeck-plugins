from __future__ import annotations

from ...adapters.persistence import llm_store


def available():
    return llm_store.default_store().available()


def get_assets(names=None):
    return llm_store.default_store().get_assets(names)


def assets_stale(name, dir_mtime, path=None, scan_version=None):
    return llm_store.default_store().assets_stale(name, dir_mtime, path, scan_version)


def upsert_assets(rows):
    return llm_store.default_store().upsert_assets(rows)


def prune_assets(names):
    return llm_store.default_store().prune_assets(names)


def upsert_model_runtime(rows):
    return llm_store.default_store().upsert_model_runtime(rows)


def upsert_runtime_if_changed(rows):
    return llm_store.default_store().upsert_runtime_if_changed(rows)


def prune_model_runtime(names):
    return llm_store.default_store().prune_model_runtime(names)


def get_model_runtime(names=None):
    return llm_store.default_store().get_model_runtime(names)


def record_model_test(ts, config, result, model=None):
    return llm_store.default_store().record_model_test(ts, config, result, model=model)


#


def record_model_samples(ts, rows):
    return llm_store.default_store().record_model_samples(ts, rows)


def sync_model_sessions(ts, live):
    return llm_store.default_store().sync_model_sessions(ts, live)


def model_usage(now=None):
    return llm_store.default_store().model_usage(now=now)


def history_model(model, hours=24, session_limit=20, test_limit=50):
    return llm_store.default_store().history_model(
        model,
        hours=hours,
        session_limit=session_limit,
        test_limit=test_limit,
    )


def models_tok_series(names, limit=20):
    return llm_store.default_store().models_tok_series(names, limit=limit)


def running_sessions(now=None):
    return llm_store.default_store().running_sessions(now=now)


def last_test_result():
    return llm_store.default_store().last_test_result()


def history_table_rows(start_ms=None, end_ms=None):
    return llm_store.default_store().history_table_rows(
        start_ms=start_ms, end_ms=end_ms
    )


def run_retention(now=None):
    return llm_store.default_store().run_retention(now=now)


def get_trust_remote_code_map():
    return llm_store.default_store().get_trust_remote_code_map()


def set_trust_remote_code(
    canonical_path: str, *, name: str, enabled: bool, code_digest: str | None = None
):
    return llm_store.default_store().set_trust_remote_code(
        canonical_path, name=name, enabled=enabled, code_digest=code_digest
    )


def snapshot_trust_remote_code(canonical_path: str) -> dict | None:
    return llm_store.default_store().snapshot_trust_remote_code(canonical_path)


def restore_trust_remote_code(canonical_path: str, entry: dict | None) -> dict:
    return llm_store.default_store().restore_trust_remote_code(canonical_path, entry)


class SqliteModelRepositoryAdapter:
    def available(self):
        return available()

    def get_assets(self, names=None):
        return get_assets(names)

    def assets_stale(self, name, dir_mtime, path=None, scan_version=None):
        return assets_stale(name, dir_mtime, path, scan_version)

    def upsert_assets(self, rows):
        return upsert_assets(rows)

    def prune_assets(self, names):
        return prune_assets(names)

    def upsert_model_runtime(self, rows):
        return upsert_model_runtime(rows)

    def upsert_runtime_if_changed(self, rows):
        return upsert_runtime_if_changed(rows)

    def prune_model_runtime(self, names):
        return prune_model_runtime(names)

    def get_model_runtime(self, names=None):
        return get_model_runtime(names)

    def record_model_test(self, ts, config, result, model=None):
        return record_model_test(ts, config, result, model=model)

    def last_test_result(self):
        return last_test_result()

    def latest_tests_by_models(self, names):
        return llm_store.default_store().latest_tests_by_models(names)

    def run_retention(self, now=None):
        return run_retention(now=now)

    def get_trust_remote_code_map(self):
        return get_trust_remote_code_map()

    def set_trust_remote_code(
        self,
        canonical_path: str,
        *,
        name: str,
        enabled: bool,
        code_digest: str | None = None,
    ):
        return set_trust_remote_code(
            canonical_path, name=name, enabled=enabled, code_digest=code_digest
        )

    def snapshot_trust_remote_code(self, canonical_path: str):
        return snapshot_trust_remote_code(canonical_path)

    def restore_trust_remote_code(self, canonical_path: str, entry: dict | None):
        return restore_trust_remote_code(canonical_path, entry)
