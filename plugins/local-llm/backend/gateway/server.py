"""The OpenAI-compatible endpoint agents talk to: one token, known models only."""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import secrets
import select
import socket
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from ..adapters.gateway_credential import CredentialUnavailableError, GatewayCredential
from ..host.model_upstream import (
    ModelNotAllowedError,
    ModelNotRunningError,
    ModelUpstream,
    RequestNotAllowedError,
    RuntimeUnreadableError,
    Target,
)
from ..host.runtime_lock import RuntimeLockTimeout
from ..redaction import redact_line
from .admission import Admission
from .errors import GatewayError

_LOG = logging.getLogger("local_llm.gateway")
BOUNDARY = "gateway-token-v1"
_ENDPOINT = "chat/completions"
_MAX_BODY = 2 << 20
_MAX_ANSWER = 64 << 20
_MAX_CONCURRENT = 64
_SOCKET_TIMEOUT_S = 60
_UPSTREAM_TIMEOUT_S = 900
DRAIN_TIMEOUT_S = 30.0
_CLIENT_TYPES = frozenset({"cli", "desktop", "web"})
_ROUTES = {
    "/v1/models": "local-llm.v1-models.read",
    "/models": "local-llm.models.read",
    "/health": "local-llm.health.read",
}
EFFORTS = {
    "none": {"enable_thinking": False},
    "minimal": {"enable_thinking": False},
    "low": {"enable_thinking": True, "reasoning_effort": "low"},
    "medium": {"enable_thinking": True, "reasoning_effort": "medium"},
    "high": {"enable_thinking": True, "reasoning_effort": "high"},
}


class GatewayServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        listener: socket.socket,
        *,
        credential: GatewayCredential,
        upstream: ModelUpstream,
        admission: Admission,
        on_streams: Callable[[int], None],
    ):
        super().__init__(listener.getsockname(), _Handler, bind_and_activate=False)
        self.socket.close()
        self.socket = listener
        self.server_address = listener.getsockname()
        self.port = int(self.server_address[1])
        self.credential, self.upstream, self.admission = credential, upstream, admission
        self.released = False
        self._on_streams = on_streams
        self._active = 0
        self._idle = threading.Condition()

    def handle_error(self, request: Any, client_address: Any) -> None:
        _LOG.exception("connection failed")

    def begin(self) -> None:
        with self._idle:
            if self.released or self._active >= _MAX_CONCURRENT:
                raise GatewayError(
                    "dependency.provider_unhealthy",
                    503,
                    "The gateway takes no more requests right now",
                    retryable=True,
                    reason="released" if self.released else "busy",
                )
            self._active += 1
            self._on_streams(self._active)

    def end(self) -> None:
        with self._idle:
            self._active -= 1
            self._on_streams(self._active)
            self._idle.notify_all()

    @property
    def active_count(self) -> int:
        with self._idle:
            return self._active

    def release(self) -> None:
        """Stop listening; answers that have begun go on."""
        with self._idle:
            if self.released:
                return
            self.released = True
        self.shutdown()

    def wait_idle(self, timeout_s: float = DRAIN_TIMEOUT_S) -> bool:
        """Wait until active requests finish or timeout_s elapses."""
        deadline = time.monotonic() + timeout_s
        with self._idle:
            while self._active > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._idle.wait(remaining)
            return True


class _Handler(BaseHTTPRequestHandler):
    server: GatewayServer
    protocol_version = "HTTP/1.1"
    server_version = "local-models-gateway"
    sys_version = ""
    timeout = _SOCKET_TIMEOUT_S

    def log_message(self, format: str, *args: Any) -> None:
        # The default would log the raw request line.
        return

    def do_GET(self) -> None:  # noqa: N802
        self._serve(self._read)

    def do_POST(self) -> None:  # noqa: N802
        self._serve(self._infer)

    def _serve(self, action: Callable[[str], None]) -> None:
        self._started = time.monotonic()
        self._request_id = secrets.token_hex(16)
        self._status, self._sent, self._error, self._gone = 0, 0, None, False
        path = self.path.split("?", 1)[0]
        self._route = _ROUTES.get(path.rstrip("/")) if self.command == "GET" else None
        if self.command == "POST" and path.startswith("/v1/"):
            self._route = "local-llm.v1-family.execute"
        try:
            self._check_source()
            action(path)
        except GatewayError as error:
            self._refuse(error)
        except (TimeoutError, ConnectionError):
            self._gone = self.close_connection = True
        except Exception:  # noqa: BLE001 the client gets a stable error, the log gets the trace
            _LOG.exception("request failed: route=%s", self._route)
            self._refuse(GatewayError("internal.error", 500, "The gateway could not finish this request"))
        finally:
            self._journal(path)

    def _refuse(self, error: GatewayError) -> None:
        self._error = error.code
        # The body may be unread, or the answer half sent.
        self.close_connection = True
        if self._status:
            return
        try:
            self._json(error.status, error.body(self._request_id))
        except (TimeoutError, ConnectionError):
            self._gone = True

    def _json(self, status: int, document: dict) -> None:
        self._send(status, "application/json", json.dumps(document, ensure_ascii=False).encode("utf-8", "replace"))

    def _send(self, status: int, content_type: str, raw: bytes) -> None:
        self._status = status
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("x-request-id", self._request_id)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)
        self._sent += len(raw)

    # who may ask

    def _check_source(self) -> None:
        """A web page must not reach this port through the user's browser."""
        own = f"127.0.0.1:{self.server.port}"
        hosts, origins = self.headers.get_all("Host") or [], self.headers.get_all("Origin") or []
        if hosts != [own] or (origins and origins != [f"http://{own}"]):
            raise GatewayError("request.invalid_source", 403, "Only programs on this computer may use the gateway")

    def _check_token(self) -> None:
        values = self.headers.get_all("Authorization") or []
        scheme, _, presented = (values[0] if len(values) == 1 else "").partition(" ")
        try:
            allowed = scheme.lower() == "bearer" and self.server.credential.matches(presented.strip())
        except CredentialUnavailableError as exc:
            _LOG.warning("gateway token cannot be used: reason=%s", exc)
            raise GatewayError(
                "provider.gateway.credentials_unavailable", 503, "The gateway token cannot be used", retryable=True
            ) from exc
        if not allowed:
            raise GatewayError(
                "auth.gateway_token_required",
                401,
                "Use the gateway token shown on the local models page",
                token_source="gateway",
            )

    # reading

    def _read(self, path: str) -> None:
        if self._route is None:
            raise GatewayError("request.route_not_registered", 404, "No such interface")
        self._check_token()
        if self._route == _ROUTES["/health"]:
            return self._json(200, self._health())
        rows = [
            {"id": target.wire, "object": "model", "owned_by": "local", "created": 0, "x_backend_port": target.port}
            for target in self._running(force="refresh" in self.path)
        ]
        self._json(200, {"object": "list", "data": sorted(rows, key=lambda row: row["id"])})

    def _running(self, *, force: bool) -> list[Target]:
        try:
            return self.server.upstream.running(self.server.upstream.targets(), force=force)
        except RuntimeUnreadableError as exc:
            _LOG.warning("running models cannot be determined: %s unreadable", exc)
            return []

    def _health(self) -> dict:
        targets, alive = self.server.upstream.targets(), {}
        running = self._running(force=False)
        for target in running:
            alive.setdefault(str(target.port), []).append(target.wire)
        return {
            "ok": True,
            "boundary": BOUNDARY,
            **self.server.credential.fingerprints(),
            "scan_ports": sorted({target.port for target in targets}),
            "scan_source": "models.json",
            "alive": alive,
            "model_count": len(running),
        }

    # inference

    def _infer(self, path: str) -> None:
        if self._route is None:
            raise GatewayError("request.route_not_registered", 404, "No such interface")
        self._check_token()
        payload = self._body()
        if path != f"/v1/{_ENDPOINT}":
            raise GatewayError("request.unknown_selector", 400, "Only chat completions are available")
        self.server.begin()
        try:
            self._answer(payload)
        finally:
            self.server.end()

    def _body(self) -> dict:
        lengths = self.headers.get_all("Content-Length") or []
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not lengths[0].isdigit():
            raise GatewayError("request.invalid_body", 400, "One Content-Length header is required")
        if (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower() != "application/json":
            raise GatewayError("request.invalid_content_type", 415, "Content-Type must be application/json")
        size = int(lengths[0])
        if size > _MAX_BODY:
            raise GatewayError("request.invalid_body", 413, "The request body is too large", max_bytes=_MAX_BODY)
        try:
            document = json.loads(self.rfile.read(size))
        except (ValueError, RecursionError) as exc:
            raise GatewayError("request.invalid_body", 400, "The request body is not valid JSON") from exc
        if not isinstance(document, dict):
            raise GatewayError("request.invalid_body", 400, "The request body must be a JSON object")
        model = document.get("model")
        if not isinstance(model, str) or not 1 <= len(model) <= 1024 or not model.isprintable():
            raise GatewayError("request.invalid_body", 400, "model is required", param="model")
        return document

    def _client_request(self, payload: dict) -> dict:
        """The optional number a client gives a request so that a retry cannot run it twice."""
        values = self.headers.get_all("X-Client-Request-Id") or []
        if not values:
            return {}
        if len(values) != 1 or not 1 <= len(values[0]) <= 512 or not all(" " <= char <= "~" for char in values[0]):
            raise GatewayError("request.invalid_header", 400, "X-Client-Request-Id is not valid")
        canonical = json.dumps(
            {"path": self.path, "provider_payload": payload}, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        digest = hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()
        return {"client_request_id": values[0], "request_hash": f"sha256:{digest}"}

    def _answer(self, payload: dict) -> None:
        admission, upstream = self.server.admission, self.server.upstream
        repeat = self._client_request(payload)
        if repeat:
            admission.check_repeat({"endpoint": _ENDPOINT, "model": payload["model"], **repeat})
        target = self._target(payload, repeat.get("client_request_id"))
        effort = payload.pop("reasoning_effort", None) or payload.pop("reasoningEffort", None)
        if effort and not payload.get("chat_template_kwargs") and str(effort).lower() in EFFORTS:
            payload["chat_template_kwargs"] = EFFORTS[str(effort).lower()]

        receipt, request_id = admission.admit({"endpoint": _ENDPOINT, "model": target.wire, **repeat})
        self._request_id = request_id or self._request_id
        self._outcome = "rejected"
        try:
            response = self._send_upstream(upstream, target, payload)
            try:
                self._relay(response, payload, target, repeat.get("client_request_id"))
            finally:
                if self._gone:
                    _shutdown_response_socket(response)
                response.close()
        finally:
            admission.settle(receipt, self._outcome)

    def _target(self, payload: dict, client_request_id: str | None) -> Target:
        """Refuse any model that is not a running configuration before anything is sent."""
        upstream = self.server.upstream
        target = upstream.resolve(payload["model"])
        try:
            if target is None:
                raise GatewayError(
                    "provider.model_not_found", 404, "This model is not configured here", param="model", reason="unknown"
                )
            upstream.pinned(payload, target)
            try:
                upstream.check(target)
            except ModelNotRunningError as exc:
                raise self._not_running() from exc
            except ModelNotAllowedError as exc:
                raise self._not_allowed(exc) from exc
        except RequestNotAllowedError as exc:
            error = GatewayError(
                "request.invalid_body", 400, f"{exc.field} is not accepted here", param=exc.field, reason="loads_other_model"
            )
            self._audit(payload["model"], error.code, client_request_id)
            raise error from exc
        except RuntimeUnreadableError as exc:
            raise self._unconfirmed() from exc
        except GatewayError as exc:
            self._audit(payload["model"], exc.code, client_request_id)
            raise
        return target

    @staticmethod
    def _not_running() -> GatewayError:
        return GatewayError(
            "provider.model_not_found", 404, "This model is not running", retryable=True, param="model", reason="not_running"
        )

    @staticmethod
    def _not_allowed(exc: ModelNotAllowedError) -> GatewayError:
        return GatewayError(
            "conflict.capability_unavailable",
            409,
            str(exc.refusal["error"]),
            param="model",
            reason=exc.refusal["code"],
            model=exc.refusal["model"],
        )

    @staticmethod
    def _unconfirmed() -> GatewayError:
        return GatewayError(
            "provider.runtime_identity_unavailable", 503, "The model's process cannot be confirmed", retryable=True
        )

    def _audit(self, model: str, code: str, client_request_id: str | None, outcome: str = "denied") -> None:
        self.server.admission.refused(model=model, outcome=outcome, code=code, client_request_id=client_request_id)

    def _send_upstream(self, upstream: ModelUpstream, target: Target, payload: dict) -> http.client.HTTPResponse:
        try:
            response = upstream.send(target, f"/v1/{_ENDPOINT}", payload, timeout_s=_UPSTREAM_TIMEOUT_S)
        except ModelNotRunningError as exc:
            raise self._not_running() from exc
        except ModelNotAllowedError as exc:
            raise self._not_allowed(exc) from exc
        except (RuntimeUnreadableError, RuntimeLockTimeout) as exc:
            raise self._unconfirmed() from exc
        except (OSError, http.client.HTTPException) as exc:
            raise GatewayError(
                "provider.upstream_unreachable", 502, f"The model cannot be reached: {type(exc).__name__}", retryable=True
            ) from exc
        if response.status < 300:
            return response
        try:
            detail = redact_line(response.read(8192).decode("utf-8", "replace"), limit=2000)
        except (OSError, http.client.HTTPException):
            detail = ""
        finally:
            response.close()
        # A redirect would lead away from the confirmed process, so it counts as a failure.
        status = response.status if response.status >= 400 else 502
        raise GatewayError(
            "provider.upstream_error", status, f"The model returned HTTP {response.status}: {detail}", retryable=status >= 500
        )

    def _relay(self, response: http.client.HTTPResponse, payload: dict, target: Target, client_request_id: str | None) -> None:
        content_type = response.headers.get("Content-Type", "application/json")
        if payload.get("stream") or "event-stream" in content_type:
            return self._relay_stream(response, target, client_request_id)
        try:
            raw = response.read(_MAX_ANSWER + 1)
        except (OSError, http.client.HTTPException) as exc:
            raise GatewayError("provider.upstream_error", 502, "The model's answer ended early", retryable=True) from exc
        if len(raw) > _MAX_ANSWER:
            raise GatewayError("provider.upstream_error", 502, "The model's answer is too large")
        self._outcome = "completed"
        self._send(response.status, content_type, raw)

    def _relay_stream(self, response: http.client.HTTPResponse, target: Target, client_request_id: str | None) -> None:
        self.close_connection = True
        self._status = response.status
        tail, done = b"", False
        stream_done = threading.Event()
        client_gone = threading.Event()
        watcher = self._watch_client_disconnect(response, stream_done, client_gone)
        try:
            self.send_response(response.status)
            self.send_header("Content-Type", response.headers.get("Content-Type", "text/event-stream"))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("x-request-id", self._request_id)
            self.end_headers()
            while True:
                try:
                    chunk = response.read1(4096)
                except (OSError, http.client.HTTPException):
                    chunk = b""
                if not chunk:
                    break
                lines = (tail + chunk).split(b"\n")
                tail = lines.pop()[-128:]
                done = done or any(line.rstrip(b"\r") == b"data: [DONE]" for line in lines)
                self.wfile.write(chunk)
                self.wfile.flush()
                self._sent += len(chunk)
        except (TimeoutError, ConnectionError):
            # The client left; the model had accepted the request.
            self._gone, self._outcome = True, "accepted"
            return
        finally:
            stream_done.set()
            if watcher is not None:
                watcher.join(timeout=0.5)
        if client_gone.is_set():
            self._gone, self._outcome = True, "accepted"
            return
        if done:
            self._outcome = "completed"
            return
        self._error = "provider.stream_truncated"
        self._audit(target.wire, self._error, client_request_id, outcome="failed")

    def _watch_client_disconnect(
        self,
        response: http.client.HTTPResponse,
        stream_done: threading.Event,
        client_gone: threading.Event,
    ) -> threading.Thread | None:
        """Detect client EOF while blocked in upstream read1() and abort the upstream socket."""
        client_sock = getattr(self, "connection", None)
        if client_sock is None or not hasattr(client_sock, "fileno") or not hasattr(client_sock, "recv"):
            return None

        def _watch() -> None:
            while not stream_done.is_set():
                try:
                    readable, _, errored = select.select([client_sock], [], [client_sock], 0.2)
                except (OSError, TypeError, ValueError):
                    return
                if not readable and not errored:
                    continue
                try:
                    peek = client_sock.recv(1, socket.MSG_PEEK)
                except OSError:
                    peek = b""
                if not peek:
                    client_gone.set()
                    _shutdown_response_socket(response)
                    return
                stream_done.wait(0.2)

        thread = threading.Thread(target=_watch, name="local-llm-gateway-disconnect-watch", daemon=True)
        thread.start()
        return thread

    def _journal(self, path: str) -> None:
        """Numbers about the request, never its content."""
        elapsed = int((time.monotonic() - self._started) * 1000)
        inference = self._route == "local-llm.v1-family.execute"
        size = self.headers.get("Content-Length") or ""
        client = (self.headers.get("X-SoiaDeck-Client-Type") or "").strip().lower()
        self.server.admission.journal(
            {
                "request_id": self._request_id,
                "method": self.command,
                "route_id": self._route,
                "owner": "local-llm",
                "surface": "model-router",
                "path_template": None if self._route is None else "/v1/*" if inference else path.rstrip("/"),
                "status": self._status,
                "elapsed_ms": elapsed,
                "client_type": client if client in _CLIENT_TYPES else "local",
                "error_code": self._error,
                "rate_limit_class": None if self._route is None else "local-command" if inference else "local-query",
                "request_bytes": int(size) if size.isdigit() and len(size) < 16 else None,
                "response_bytes": self._sent,
                "slow": elapsed >= 2000 and not inference,
                "disconnected": self._gone,
            }
        )
        if self._error or self._gone:
            _LOG.info(
                "request ended: route=%s status=%d code=%s gone=%s duration_ms=%d request_id=%s",
                self._route,
                self._status,
                self._error,
                self._gone,
                elapsed,
                self._request_id,
            )


def _shutdown_response_socket(response: object) -> bool:
    """Wake any thread blocked in read1() by shutting down the raw socket."""
    seen: set[int] = set()
    current: object = response
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        shutdown = getattr(current, "shutdown", None)
        if callable(shutdown):
            try:
                shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            return True
        for attr in ("_sock", "raw", "fp"):
            nxt = getattr(current, attr, None)
            if nxt is not None and id(nxt) not in seen:
                current = nxt
                break
        else:
            break
    return False
