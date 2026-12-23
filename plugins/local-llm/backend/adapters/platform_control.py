"""Calls back to the host with the control credential; answers are data, never trusted code."""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request

_LOG = logging.getLogger("local_llm.platform")
_TIMEOUT_S = 2.0
_MAX_BYTES = 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The credential goes to the host's own address and nowhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


class PlatformUnavailableError(RuntimeError):
    """The host did not answer, or refused."""


class PlatformControl:
    def __init__(self, url: str | None, token: str | None):
        self._url, self._token = url, token

    @classmethod
    def from_environment(cls) -> PlatformControl:
        """Take the credential out of the environment so no child can inherit it."""
        return cls(
            os.environ.pop("PLUGIN_MODEL_GATEWAY_CONTROL_URL", None),
            os.environ.pop("PLUGIN_MODEL_GATEWAY_CONTROL_TOKEN", None),
        )

    def call(self, action: str, body: dict) -> dict:
        if not self._url or not self._token:
            raise PlatformUnavailableError("not_granted")
        request = urllib.request.Request(
            f"{self._url}{action}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._token}"},
            method="POST",
        )
        try:
            with _OPENER.open(request, timeout=_TIMEOUT_S) as reply:
                document = json.loads(reply.read(_MAX_BYTES))
        except urllib.error.HTTPError as exc:
            exc.close()
            raise PlatformUnavailableError(f"http_{exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise PlatformUnavailableError(type(exc).__name__) from exc
        if not isinstance(document, dict):
            raise PlatformUnavailableError("invalid_answer")
        return document

    def trust_records(self, *, model_name: str | None, limit: int) -> list[dict]:
        body: dict = {"limit": limit}
        if model_name:
            body["model_name"] = model_name
        records = self.call("audit-query", body).get("records")
        return [row for row in records if isinstance(row, dict)] if isinstance(records, list) else []
