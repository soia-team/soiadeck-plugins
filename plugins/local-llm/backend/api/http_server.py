"""Loopback HTTP server: checks the proxy credential, size and path before any handler runs."""

from __future__ import annotations

import hmac
import json
import logging
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from ..composition import Services
from ..errors import ApiError
from ..host.runtime_lock import RuntimeLockTimeout
from ..service.chat_service import Answer
from .commands import COMMANDS, execute
from .query import Query
from .routes import (
    GET_ROUTES,
    INTERNAL_GET_ROUTES,
    INTERNAL_POST_ROUTES,
    PREFIX,
    operation,
)

_LOG = logging.getLogger("local_llm.http")
_READ_TIMEOUT_S = 15
_MAX_INTERNAL_BODY = 256 * 1024
_MAX_TARGET = 40 * 1024
_MAX_CONCURRENT = 32
_OPERATION_ID = re.compile(r"op_[0-9a-f]{32}\Z")
_KEY = re.compile(r"[\x21-\x7e]{1,255}\Z")
_REQUEST_ID = re.compile(r"[A-Za-z0-9._:~-]{1,128}\Z")


class PluginServer(ThreadingHTTPServer):
    """Bounds how many requests run at once; the rest are told to retry."""

    daemon_threads = True

    def __init__(self, address: tuple[str, int], services: Services, proxy_token: str):
        self.services = services
        self.proxy_token = proxy_token.encode()
        self.slots = threading.BoundedSemaphore(_MAX_CONCURRENT)
        super().__init__(address, _RequestHandler)


class _RequestHandler(BaseHTTPRequestHandler):
    server: PluginServer
    timeout = _READ_TIMEOUT_S
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        self._serve("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._serve("POST")

    def _serve(self, method: str) -> None:
        started = time.monotonic()
        given = self.headers.get("X-Request-Id") or ""
        request_id = given if _REQUEST_ID.match(given) else ""
        path = ""
        try:
            if not self._from_host():
                raise ApiError("permission.capability_denied", "Forbidden")
            if len(self.path) > _MAX_TARGET:
                raise ApiError("request.invalid_query", "The request target is too long")
            target = urlsplit(self.path)
            path = target.path
            if path.startswith("/_internal/"):
                status, body = self._dispatch(method, path, target.query)
            elif self.server.slots.acquire(blocking=False):
                try:
                    status, body = self._dispatch(method, path, target.query)
                    if isinstance(body, Answer):
                        self._stream(body)
                        return
                finally:
                    self.server.slots.release()
            else:
                raise ApiError("dependency.provider_unhealthy", "Too many requests are running", reason="busy")
        except ApiError as error:
            status, body = error.status, error.body(request_id)
        except (TimeoutError, ConnectionError):
            self.close_connection = True
            return
        except RuntimeLockTimeout:
            error = ApiError("conflict.operation_in_progress", "Models are being started or stopped; try again")
            status, body = error.status, error.body(request_id)
        except Exception as exc:  # noqa: BLE001 the caller gets a stable error, the log gets the type
            _LOG.exception("request failed: method=%s path=%s error=%s", method, path, type(exc).__name__)
            error = ApiError("internal.error", "The plugin could not finish this request")
            status, body = error.status, error.body(request_id)
        if status >= 400:
            _LOG.info(
                "request refused: method=%s path=%s status=%d duration_ms=%d request_id=%s",
                method,
                path,
                status,
                int((time.monotonic() - started) * 1000),
                request_id or "-",
            )
        self._reply(status, body)

    def _stream(self, answer: Answer) -> None:
        """Pass bytes on as they come; a reader who leaves ends the model's answer too."""
        chunks = answer.chunks()
        # Started before anything can fail: closing an unstarted generator would skip its cleanup.
        first = next(chunks)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(first)
            self.wfile.flush()
            for chunk in chunks:
                self.wfile.write(chunk)
                self.wfile.flush()
        except OSError:
            pass
        finally:
            chunks.close()
            self.close_connection = True

    def _dispatch(self, method: str, path: str, raw_query: str) -> tuple[int, dict | Answer]:
        services = self.server.services
        if method == "POST":
            action = INTERNAL_POST_ROUTES.get(path)
            if action is not None:
                return action(services, self._body(_MAX_INTERNAL_BODY))
            route = path.removeprefix(PREFIX)
            command = COMMANDS.get(route) if route != path else None
            if command is not None:
                key = self._idempotency_key() if command.keyed else ""
                if raw_query:
                    raise ApiError("request.invalid_body", "Parameters belong in the request body")
                answer = execute(services, command, route, self._body(command.body_limit), key)
                if not isinstance(answer, Answer):
                    return answer
                return 200, answer if answer.stream else answer.document()
        elif path.startswith(f"{PREFIX}/operations/"):
            operation_id = path.removeprefix(f"{PREFIX}/operations/")
            if _OPERATION_ID.match(operation_id):
                return 200, operation(services, operation_id)
        else:
            handler = GET_ROUTES.get(path) or INTERNAL_GET_ROUTES.get(path)
            if handler is not None:
                return 200, handler(services, Query(raw_query))
        raise ApiError("resource.not_found", "No such interface", resource="route")

    def _from_host(self) -> bool:
        values = self.headers.get_all("X-SoiaDeck-Proxy-Token") or []
        expected = self.server.proxy_token
        return bool(expected) and len(values) == 1 and hmac.compare_digest(values[0].encode(), expected)

    def _idempotency_key(self) -> str:
        values = self.headers.get_all("Idempotency-Key") or []
        if len(values) != 1 or not _KEY.match(values[0]):
            raise ApiError("request.invalid_header", "One valid Idempotency-Key is required", field="Idempotency-Key")
        return values[0]

    def _body(self, limit: int) -> dict:
        lengths = self.headers.get_all("Content-Length") or []
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not lengths[0].isdigit():
            raise ApiError("request.invalid_body", "One Content-Length header is required")
        size = int(lengths[0])
        if size > limit:
            raise ApiError("request.invalid_body", "The request body is too large", max_bytes=limit)
        try:
            document = json.loads(self.rfile.read(size) or b"{}")
        except ValueError as exc:
            raise ApiError("request.invalid_body", "The request body is not valid JSON") from exc
        if not isinstance(document, dict):
            raise ApiError("request.invalid_body", "The request body must be a JSON object")
        return document

    def _reply(self, status: int, body: dict) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8", "replace")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            if status == 503:
                self.send_header("Retry-After", "2")
            self.end_headers()
            self.wfile.write(raw)
        except (TimeoutError, ConnectionError):
            self.close_connection = True
