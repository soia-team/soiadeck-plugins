"""Existing retention policies over atomic owner repository commands."""

from __future__ import annotations

import time

from ._shared import _guarded, _int
from .schema import (
    MARKET_RETENTION_DAYS,
    SAMPLE_RETENTION_DAYS,
    SESSION_RETENTION_DAYS,
    TEST_RETENTION_DAYS,
)


class RetentionMixin:
    @_guarded(0)
    def prune_sample_log(self, days=SAMPLE_RETENTION_DAYS, now=None) -> int:
        """Delete resource-sample rows older than the retention window.

        Args:
            days (int): Retention window in days (rows older than this are
                deleted); clamped to at least 1 day.
            now (int | None): Override "current time" used to compute the cutoff;
                defaults to `time.time()`.

        Returns:
            int: Rows deleted from `t_llm_samples`; the `_guarded` default 0 when
            the store is unavailable.
        """
        cutoff = (_int(now) or int(time.time())) - max(1, int(days)) * 86400
        return self._command(
            lambda repository, _now: repository.prune_samples((cutoff,))
        )

    @_guarded(0)
    def prune_test_log(self, days=TEST_RETENTION_DAYS, now=None) -> int:
        """Delete test-run rows older than the retention window.

        Args:
            days (int): Retention window in days; clamped to at least 1 day.
            now (int | None): Override "current time" used to compute the cutoff;
                defaults to `time.time()`.

        Returns:
            int: Rows deleted from `t_llm_tests`; the `_guarded` default 0 when the
            store is unavailable.
        """
        cutoff = (_int(now) or int(time.time())) - max(1, int(days)) * 86400
        return self._command(lambda repository, _now: repository.prune_tests((cutoff,)))

    @_guarded(0)
    def prune_session_log(self, days=SESSION_RETENTION_DAYS, now=None) -> int:
        """Delete ended session rows older than the retention window.

        Args:
            days (int): Retention window in days; clamped to at least 1 day.
                Only sessions with `started_at` before the cutoff AND a non-null
                `ended_at` are deleted — still-open sessions are never pruned.
            now (int | None): Override "current time" used to compute the cutoff;
                defaults to `time.time()`.

        Returns:
            int: Rows deleted from `t_llm_sessions`; the `_guarded` default 0 when
            the store is unavailable.
        """
        cutoff = (_int(now) or int(time.time())) - max(1, int(days)) * 86400
        return self._command(
            lambda repository, _now: repository.prune_sessions((cutoff,))
        )

    @_guarded(dict)
    def run_retention(self, now=None) -> dict:
        """Apply all local-llm retention policies in independently safe writes.

        Args:
            now (int | None): Override "current time" shared by every sub-prune's
                cutoff calculation; defaults to `time.time()`.

        Returns:
            dict: `{"t_llm_samples","t_llm_tests","t_llm_sessions","market_cache"}`
            -> rows deleted by each independent prune; the `_guarded` default `{}`
            when the store is unavailable.
        """
        now_i = _int(now) or int(time.time())
        return {
            "t_llm_samples": self.prune_sample_log(now=now_i),
            "t_llm_tests": self.prune_test_log(now=now_i),
            "t_llm_sessions": self.prune_session_log(now=now_i),
            "market_cache": self.market_prune(now=now_i),
        }

    @_guarded(0)
    def market_prune(self, days=MARKET_RETENTION_DAYS, now=None) -> int:
        cutoff = (_int(now) or int(time.time())) - max(1, int(days)) * 86400

        def op(repository, _now):
            n = 0
            n += repository.prune_details((cutoff,))
            n += repository.prune_model_tags((cutoff,))
            n += repository.prune_market_models((cutoff,))
            return n

        return self._command(op)
