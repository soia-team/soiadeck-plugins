"""Run long tasks once per request key and keep their outcome."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from ..adapters.persistence.operations_store import (
    UNFINISHED,
    OperationsStore,
    OperationsUnavailableError,
)
from ..adapters.write_gate import NotActiveError
from ..errors import ApiError
from ..messages import MESSAGES
from ..redaction import redact_line

_LOG = logging.getLogger("local_llm.operations")

# These continue under the next plugin version; everything else ends with this process.
_RESUMABLE = frozenset({"model_start", "market_install"})
_HAND_OVER_WAIT_S = 1.5


class OperationFailed(Exception):
    """The task ran and did not succeed; *result* still tells what it did."""

    def __init__(self, code: str, *, result: dict | None = None, **details: Any):
        super().__init__(code)
        self.code, self.result = code, result
        self.details = {key: value for key, value in details.items() if value is not None}


class OperationInterrupted(Exception):
    """The user cancelled the task."""


class OperationHandedOver(Exception):
    """The task goes on in another process; this one must not record an outcome."""


class Task:
    """What a running operation may use: its id, its parameters and two stop signals."""

    def __init__(self, operation_id: str, params: dict):
        self.id, self.params = operation_id, params
        self.stopping = threading.Event()
        self.cancelled = False
        self.progress: Callable[[], dict | None] = lambda: None

    def cancel(self) -> None:
        self.cancelled = True
        self.stopping.set()

    def raise_if_stopping(self) -> None:
        if self.stopping.is_set():
            raise OperationInterrupted if self.cancelled else OperationHandedOver


Runner = Callable[[Task], dict]


def request_digest(route: str, body: dict) -> str:
    raw = json.dumps([route, body], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8", "surrogatepass")).hexdigest()


def error_document(code: str, details: dict) -> dict:
    document = {"code": code, "message_key": f"errors.{code}", "details": details}
    if code in MESSAGES:
        document["message"] = MESSAGES[code].format_map(_Lenient(details))
    return document


class _Lenient(dict):
    def __missing__(self, key: str) -> str:
        return "?"


class Operations:
    def __init__(self, store: OperationsStore, *, after_each: Callable[[], None] = lambda: None):
        self._store = store
        self._after_each = after_each
        self._lock = threading.Lock()
        self._tasks: dict[str, Task] = {}
        self._groups: dict[str, str] = {}
        self._labels: dict[str, tuple[str, str]] = {}

    # requests

    def replay(self, key: str, digest: str) -> dict | None:
        """Return the operation an earlier request with this key created."""
        row = self._guard(lambda: self._store.by_key(key))
        if row is None:
            return None
        if row["request_digest"] != digest:
            raise ApiError("conflict.idempotency", "This Idempotency-Key was used for a different request")
        return row

    def submit(self, kind: str, subject: str | None, *, key: str, digest: str, group: str, params: dict, run: Runner):
        """Create and start an operation, or return the one this key already created."""
        operation_id = f"op_{uuid.uuid4().hex}"
        with self._lock:
            busy = self._groups.get(group)
            if busy is not None:
                raise ApiError(
                    "conflict.operation_in_progress", "Another task is still running", operation_id=busy, group=group
                )
            self._groups[group] = operation_id
        try:
            created = self._guard(lambda: self._store.insert(self._row(operation_id, kind, subject, key, digest, params)))
        except BaseException:
            self._leave(group)
            raise
        if not created:
            self._leave(group)
            return self.accepted(self.replay(key, digest) or {}, replayed=True)
        self._launch(operation_id, kind, subject, group, params, run)
        return 202, {"operation_id": operation_id, "state": "queued"}

    def immediate(self, kind: str, subject: str | None, *, key: str, digest: str, run: Callable[[], dict]):
        """Run a short command under its key and answer a repeat with the stored outcome."""
        operation_id = f"op_{uuid.uuid4().hex}"
        row = self._row(operation_id, kind, subject, key, digest, {}, listed=False)
        if not self._guard(lambda: self._store.insert(row)):
            return self.stored_answer(self.replay(key, digest) or {})
        try:
            result = run()
        except BaseException:
            self._quietly(lambda: self._store.forget(operation_id))
            raise
        self._guard(lambda: self._store.finish(operation_id, "succeeded", result=result, error=None))
        return 200, result

    @staticmethod
    def accepted(row: dict, *, replayed: bool = False):
        body = {"operation_id": row.get("operation_id"), "state": row.get("state")}
        return 202, {**body, "replayed": True} if replayed else body

    @staticmethod
    def stored_answer(row: dict):
        if row.get("state") != "succeeded":
            raise ApiError(
                "conflict.operation_in_progress", "The first request is not finished", operation_id=row.get("operation_id")
            )
        return 200, {**(row["result"] or {}), "replayed": True}

    @staticmethod
    def _row(operation_id, kind, subject, key, digest, params, *, listed=True) -> dict:
        return {
            "operation_id": operation_id,
            "kind": kind,
            "subject": subject,
            "request_key": key,
            "request_digest": digest,
            "params": params,
            "listed": listed,
        }

    @staticmethod
    def _guard(call: Callable[[], Any]) -> Any:
        try:
            return call()
        except OperationsUnavailableError as exc:
            raise ApiError("storage.control_unavailable", "The task record cannot be used", reason=str(exc)) from exc

    @staticmethod
    def _quietly(call: Callable[[], Any]) -> None:
        try:
            call()
        except (OperationsUnavailableError, NotActiveError) as exc:
            _LOG.warning("operation state not saved: %s", type(exc).__name__)

    # running

    def _launch(self, operation_id, kind, subject, group, params, run: Runner) -> None:
        task = Task(operation_id, params)
        with self._lock:
            self._groups[group] = operation_id
            self._tasks[operation_id] = task
            self._labels[operation_id] = (kind, subject or kind)
        threading.Thread(
            target=self._work, args=(task, kind, group, run), name=f"local-llm-{kind}", daemon=True
        ).start()

    def _work(self, task: Task, kind: str, group: str, run: Runner) -> None:
        outcome: tuple[str, dict | None, dict | None] | None
        try:
            self._store.start(task.id)
            outcome = ("succeeded", run(task), None)
        except (OperationHandedOver, NotActiveError):
            outcome = None
        except OperationInterrupted:
            outcome = ("interrupted", None, error_document("operation.cancelled", {}))
        except OperationFailed as exc:
            outcome = ("failed", exc.result, error_document(exc.code, exc.details))
        except ApiError as exc:
            details = dict(exc.details)
            outcome = ("failed", None, error_document(details.pop("reason", exc.code), details))
        except Exception as exc:  # noqa: BLE001 every other failure is recorded, not lost
            _LOG.exception("operation failed: id=%s kind=%s", task.id, kind)
            outcome = ("failed", None, error_document("operation.failed", {"detail": redact_line(type(exc).__name__)}))
        if outcome is not None:
            state, result, error = outcome
            self._quietly(lambda: self._store.finish(task.id, state, result=result, error=error))
            _LOG.info("operation finished: id=%s kind=%s state=%s code=%s", task.id, kind, state, (error or {}).get("code"))
        with self._lock:
            self._tasks.pop(task.id, None)
            self._labels.pop(task.id, None)
        self._leave(group, task.id)
        if outcome is not None:
            self._quietly(self._after_each)

    def _leave(self, group: str, operation_id: str | None = None) -> None:
        with self._lock:
            if operation_id is None or self._groups.get(group) == operation_id:
                self._groups.pop(group, None)

    def cancel(self, operation_id: str) -> bool:
        with self._lock:
            task = self._tasks.get(operation_id)
        if task is None:
            return False
        task.cancel()
        return True

    # reading

    def get(self, operation_id: str) -> dict | None:
        row = self._guard(lambda: self._store.by_id(operation_id))
        return self._public(row) if row is not None else None

    def recent(self, *, active: bool, limit: int) -> list[dict]:
        rows = self._guard(lambda: self._store.recent(active=active, limit=limit))
        out = [self._public(row) for row in rows]
        for row in out:
            row.pop("result")
        return out

    def _public(self, row: dict) -> dict:
        names = ("operation_id", "kind", "subject", "state", "created_at", "started_at", "finished_at", "result", "error")
        with self._lock:
            task = self._tasks.get(row["operation_id"])
        progress = task.progress() if task is not None and row["state"] in UNFINISHED else None
        return {**{name: row[name] for name in names}, "progress": progress}

    def running(self) -> list[tuple[str, str]]:
        """(kind, label) of everything this process is working on."""
        with self._lock:
            return list(self._labels.values())

    # changing hands

    def hand_over(self) -> None:
        """Stop what the next version will pick up; the partial work stays where it is."""
        with self._lock:
            tasks = [task for key, task in self._tasks.items() if self._labels[key][0] in _RESUMABLE]
        for task in tasks:
            task.stopping.set()
        # Wait for the threads, or a quick return to this process would find them still listed.
        deadline = time.monotonic() + _HAND_OVER_WAIT_S
        while time.monotonic() < deadline:
            with self._lock:
                if not any(task.id in self._tasks for task in tasks):
                    return
            time.sleep(0.02)

    def resume(self, runners: dict[str, tuple[Callable[[dict], str], Runner]]) -> None:
        """Pick up unfinished work of an earlier process, and close what cannot continue."""
        for row in self._store.unfinished():
            with self._lock:
                if row["operation_id"] in self._tasks:
                    continue
            entry = runners.get(row["kind"])
            if entry is None:
                error = error_document("operation.interrupted", {})
                self._store.finish(row["operation_id"], "interrupted", result=None, error=error)
                continue
            group, run = entry[0](row["params"]), entry[1]
            _LOG.info("operation continues: id=%s kind=%s", row["operation_id"], row["kind"])
            self._launch(row["operation_id"], row["kind"], row["subject"], group, row["params"], run)
