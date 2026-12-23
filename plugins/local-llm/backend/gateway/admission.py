"""Ask the host whether a request may run, and tell it how the request ended."""

from __future__ import annotations

import logging
import queue
import threading

from ..adapters.platform_control import PlatformControl, PlatformUnavailableError
from .errors import GatewayError, host_unavailable

_LOG = logging.getLogger("local_llm.gateway.host")
_JOURNAL_ROWS = 2000
_JOURNAL_BATCH = 50
_LOG_EVERY = 100


class Admission:
    def __init__(self, control: PlatformControl):
        self._control = control
        self._journal: queue.Queue[dict] = queue.Queue(maxsize=_JOURNAL_ROWS)
        self._lost = 0

    def start(self) -> None:
        threading.Thread(target=self._report, name="local-llm-gateway-journal", daemon=True).start()

    # Before a model is asked, silence from the host means no.

    def _ask(self, action: str, body: dict) -> dict:
        try:
            status, document = self._control.exchange(action, body)
        except PlatformUnavailableError as exc:
            _LOG.warning("host did not answer: action=%s reason=%s", action, exc)
            raise host_unavailable() from exc
        if status == 200:
            return document
        error = document.get("error")
        error = error if isinstance(error, dict) else {}
        code = error.get("code")
        # The client's own token was fine, so a problem with ours must not look like theirs.
        if not isinstance(code, str) or status in (400, 401) or status >= 500:
            _LOG.warning("host refused: action=%s status=%d code=%s", action, status, code)
            raise host_unavailable()
        details = error.get("details")
        refusal = GatewayError(
            code, status, str(error.get("message") or code), retryable=error.get("retryable") is True
        )
        refusal.details = details if isinstance(details, dict) else {}
        raise refusal

    def check_repeat(self, request: dict) -> None:
        """Refuse a request number that was used before, even when its model is not running now."""
        disposition = self._ask("inspect", request).get("disposition")
        if disposition == "new":
            return
        code = "conflict.idempotency" if disposition == "idempotency" else "conflict.replay_unavailable"
        raise GatewayError(code, 409, "This request was already sent")

    def admit(self, request: dict) -> tuple[str | None, str | None]:
        """Return the receipt to settle, if any, and the number the host audits this under."""
        answer = self._ask("admit", request)
        if answer.get("ok") is not True:
            raise host_unavailable()
        receipt, request_id = answer.get("receipt"), answer.get("request_id")
        return receipt if isinstance(receipt, str) else None, request_id if isinstance(request_id, str) else None

    # Afterwards the answer is already on its way; failing to report changes nothing for the client.

    def _tell(self, action: str, body: dict) -> bool:
        try:
            status, _document = self._control.exchange(action, body)
        except PlatformUnavailableError as exc:
            _LOG.warning("not reported: action=%s reason=%s", action, exc)
            return False
        if status != 200:
            _LOG.warning("not reported: action=%s status=%d", action, status)
        return status == 200

    def settle(self, receipt: str | None, outcome: str) -> None:
        """An unsettled receipt stays in progress, so the same request cannot run twice."""
        if receipt is not None:
            self._tell("settle", {"receipt": receipt, "outcome": outcome})

    def refused(self, *, model: str, outcome: str, code: str, client_request_id: str | None) -> None:
        body = {"kind": "inference", "endpoint": "chat/completions", "model": model, "outcome": outcome, "error_code": code}
        if client_request_id is not None:
            body["client_request_id"] = client_request_id
        self._tell("audit", body)

    def journal(self, row: dict) -> None:
        try:
            self._journal.put_nowait(row)
        except queue.Full:
            self._count_lost(1)

    def _count_lost(self, rows: int) -> None:
        before, self._lost = self._lost, self._lost + rows
        if before == 0 or before // _LOG_EVERY != self._lost // _LOG_EVERY:
            _LOG.warning("request rows not reported: total=%d", self._lost)

    def _report(self) -> None:
        while True:
            rows = [self._journal.get()]
            while len(rows) < _JOURNAL_BATCH:
                try:
                    rows.append(self._journal.get_nowait())
                except queue.Empty:
                    break
            if not self._tell("journal", {"items": rows}):
                self._count_lost(len(rows))
