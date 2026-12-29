"""Send one chat request to a local model and pass its answer on."""

from __future__ import annotations

import http.client
import json
import logging
import os
import queue
import re
import socket
import threading
import time
from collections.abc import Iterator

from ..adapters.persistence.operations_store import (
    OperationsStore,
    OperationsUnavailableError,
)
from ..errors import ApiError
from ..host.model_upstream import (
    ModelNotAllowedError,
    ModelNotRunningError,
    RuntimeUnreadableError,
)
from ..host.runtime_lock import RuntimeLockTimeout
from ..ports.local_inference_http import LocalInferenceHttpError
from .operations import request_digest

_LOG = logging.getLogger("local_llm.chat")
_MESSAGE_ID = re.compile(r"cm_[0-9a-f]{32}\Z")
_GENERATION = re.compile(r"rg1_[0-9a-f]{16}\Z")
_EFFORT_VALUES = re.compile(r"reasoning_effort[^\n]{0,80}?\bnot\s+in\s*[\(\[]([^\)\]]*)[\)\]]")
_QUOTED = re.compile(r"['\"]([A-Za-z0-9_-]{1,24})['\"]")
_ROLES = frozenset({"system", "user", "assistant"})
_EFFORTS = {
    "none": {"enable_thinking": False},
    "minimal": {"enable_thinking": False},
    "low": {"enable_thinking": True, "reasoning_effort": "low"},
    "medium": {"enable_thinking": True, "reasoning_effort": "medium"},
    "high": {"enable_thinking": True, "reasoning_effort": "high"},
}
_DEFAULT_MAX_TOKENS, _MAX_TOKENS = 2048, 32768
_UPSTREAM_TIMEOUT_S = 900
_PLAIN_TIMEOUT_S = 28
_KEEP_ALIVE_S = 15.0
_MAX_ANSWER_BYTES = 8 << 20
_PATH = "/v1/chat/completions"
_GATEWAY_CODE = re.compile(r'"code":\s*"([a-z_.]{1,64})"')
_TRUNCATED = b'data: {"error": "provider.stream_truncated"}\n\n'


class ChatService:
    def __init__(self, *, serve, snapshot, http, store: OperationsStore, runtime, generation, upstream, lock, gateway):
        self._serve = serve
        self._snapshot = snapshot
        self._http = http
        self._store = store
        self._runtime = runtime
        self._generation = generation
        self._upstream = upstream
        self._lock = lock
        self._gateway = gateway

    def capabilities(self, model: str) -> dict:
        config, port, path = self._target(model, missing="resource.not_found")
        text = ""
        found = False
        try:
            with open(os.path.join(path, "chat_template.jinja"), encoding="utf-8", errors="replace") as handle:
                text, found = handle.read(1 << 20), True
        except OSError:
            pass
        values = _EFFORT_VALUES.search(text)
        caps = {
            "template_found": found,
            "thinking": "enable_thinking" in text,
            "effort": "reasoning_effort" in text,
            "values": _QUOTED.findall(values.group(1)) if values else [],
        }
        return {"config": config, "port": port, "model": path, "router_port": self._gateway.port(), "caps": caps}

    def _target(self, model: object, *, missing: str) -> tuple[str, int, str]:
        name = model.strip() if isinstance(model, str) else ""
        specs = self._serve.specs()
        config = name if name in specs else self._serve.config_for_model(name) if name else None
        spec = specs.get(config) or {}
        port = spec.get("port")
        path = spec.get("model") or (self._snapshot.served_model_id(port) if port else None)
        if not config or not port or not path:
            details = {"resource": "model"} if missing == "resource.not_found" else {"field": "model"}
            raise ApiError(missing, "No launch configuration for this model", **details)
        return config, port, path

    def _payload(self, body: dict, path: str) -> dict:
        messages = body.get("messages")
        kept = []
        for item in messages if isinstance(messages, list) else []:
            role = item.get("role") if isinstance(item, dict) else None
            content = item.get("content") if isinstance(item, dict) else None
            if role not in _ROLES or not isinstance(content, str):
                raise ApiError("request.invalid_body", "Each message needs a role and text", field="messages")
            if content.strip():
                kept.append({"role": role, "content": content})
        if not kept:
            raise ApiError("request.invalid_body", "messages is empty", field="messages")
        wire = next((s["model_id"] for s in self._serve.specs().values() if s["model"] == path and s.get("model_id")), path)
        payload = {"model": wire, "messages": kept, "stream": body.get("stream") is True}
        payload["max_tokens"] = _number(body, "max_tokens", 1, _MAX_TOKENS, whole=True) or _DEFAULT_MAX_TOKENS
        temperature = _number(body, "temperature", 0, 2)
        if temperature is not None:
            payload["temperature"] = float(temperature)
        effort = body.get("reasoning_effort")
        if effort is not None and not isinstance(effort, str):
            raise ApiError("request.invalid_body", "reasoning_effort must be text", field="reasoning_effort")
        effort = (effort or "").strip().lower()
        if effort:
            payload["chat_template_kwargs"] = _EFFORTS.get(effort) or {"enable_thinking": True, "reasoning_effort": effort}
        if payload["stream"]:
            payload["stream_options"] = {"include_usage": True}
        return payload

    def open(self, body: dict) -> Answer:
        """Accept one message id once, prove the model is still the same, then call it."""
        message_id, expected = body.get("client_message_id"), body.get("runtime_generation")
        if not isinstance(message_id, str) or not _MESSAGE_ID.match(message_id):
            raise ApiError("request.invalid_body", "client_message_id is not valid", field="client_message_id")
        if not isinstance(expected, str) or not _GENERATION.match(expected):
            raise ApiError("request.invalid_body", "runtime_generation is not valid", field="runtime_generation")
        config, port, path = self._target(body.get("model"), missing="request.invalid_body")
        payload = self._payload(body, path)
        digest = request_digest(config, {"payload": payload, "runtime_generation": expected})
        try:
            accepted = self._store.accept_chat(message_id, digest)
        except OperationsUnavailableError as exc:
            raise ApiError("storage.control_unavailable", "The request could not be recorded", reason=str(exc)) from exc
        if accepted != "new":
            code = "conflict.idempotency" if accepted == "changed" else "conflict.replay_unavailable"
            raise ApiError(code, "This message was already sent")
        started = time.monotonic()
        route = {"via": "direct", "port": port}
        try:
            with self._lock.sending():
                row = self._runtime.rows_by_config(force=True).get(config)
                actual = self._generation.model_generation(config, row)
            if actual is None or actual != expected:
                raise ApiError(
                    "conflict.runtime_generation", "The model's process has changed", current_runtime_generation=actual
                )
            response = self._call(config, payload, route)
        except RuntimeLockTimeout as exc:
            self._settle(message_id, "rejected")
            raise ApiError(
                "conflict.operation_in_progress", "Models are being started or stopped; try again"
            ) from exc
        except BaseException:
            self._settle(message_id, "rejected")
            raise
        return Answer(self, message_id, config, path, route, response, started, stream=payload["stream"])

    def _call(self, config: str, payload: dict, route: dict):
        timeout = _UPSTREAM_TIMEOUT_S if payload["stream"] else _PLAIN_TIMEOUT_S
        access = self._gateway.access()
        if access is not None:
            port, token = access
            direct = dict(route)
            route.update(via="router", port=port)
            try:
                # The gateway only knows configurations and puts in the model that belongs to one.
                return self._http.open_chat_upstream(
                    f"http://127.0.0.1:{port}{_PATH}", {**payload, "model": config}, token=token, timeout=timeout
                )
            except LocalInferenceHttpError as exc:
                code = _GATEWAY_CODE.search(exc.detail or "")
                raise ApiError(
                    "provider.upstream_error",
                    "The gateway or the model refused the request",
                    http_status=exc.status,
                    gateway_code=code.group(1) if code else None,
                    route=route,
                ) from exc
            except OSError as exc:
                if not isinstance(getattr(exc, "reason", exc), ConnectionRefusedError):
                    # It may already have passed the request on, so sending it again could run it twice.
                    raise self._unreachable(exc, route) from exc
                route.update(direct)
        return self._call_directly(config, payload, route, timeout)

    def _call_directly(self, config: str, payload: dict, route: dict, timeout: float):
        """Without a gateway the plugin sends the request itself, under the same checks."""
        target = self._upstream.resolve(config)
        if target is None:
            raise ApiError("request.invalid_body", "No launch configuration for this model", field="model")
        try:
            response = self._upstream.send(target, _PATH, payload, timeout_s=timeout)
        except ModelNotRunningError as exc:
            raise ApiError("conflict.runtime_generation", "The model is no longer running") from exc
        except ModelNotAllowedError as exc:
            raise ApiError(
                "conflict.capability_unavailable",
                str(exc.refusal["error"]),
                reason=exc.refusal["code"],
                model=exc.refusal["model"],
            ) from exc
        except RuntimeUnreadableError as exc:
            raise ApiError(
                "conflict.capability_unavailable", "The model's process cannot be confirmed", reason="port_owner_unknown"
            ) from exc
        except (OSError, http.client.HTTPException) as exc:
            raise self._unreachable(exc, route) from exc
        if response.status >= 300:
            status = response.status
            response.close()
            raise ApiError("provider.upstream_error", "The model refused the request", http_status=status, route=route)
        return response

    @staticmethod
    def _unreachable(exc: Exception, route: dict) -> ApiError:
        _LOG.info("model not reachable: via=%s port=%s error=%s", route["via"], route["port"], type(exc).__name__)
        return ApiError("provider.upstream_unreachable", "The model cannot be reached", route=route)

    def _settle(self, message_id: str, state: str) -> None:
        try:
            self._store.settle_chat(message_id, state)
        except (OperationsUnavailableError, RuntimeError) as exc:
            _LOG.warning("chat outcome not saved: %s", type(exc).__name__)


class Answer:
    """One open answer; exactly one of :meth:`document` and :meth:`chunks` is used."""

    def __init__(self, service: ChatService, message_id, config, path, route, response, started, *, stream: bool):
        self._service, self._message_id = service, message_id
        self._config, self._path, self._route = config, path, route
        self._response, self._started = response, started
        self.stream = stream

    def document(self) -> dict:
        state = "rejected"
        try:
            raw = self._response.read(_MAX_ANSWER_BYTES + 1)
            if len(raw) > _MAX_ANSWER_BYTES:
                raise ApiError("provider.upstream_error", "The answer is too large", route=self._route)
            document = json.loads(raw)
            choice = (document.get("choices") or [{}])[0] or {}
            state = "completed"
        except (ValueError, AttributeError, OSError) as exc:
            raise ApiError("provider.upstream_error", "The answer cannot be read", route=self._route) from exc
        finally:
            self._response.close()
            self._service._settle(self._message_id, state)
        took = time.monotonic() - self._started
        message, usage = choice.get("message") or {}, document.get("usage") or {}
        tokens = usage.get("completion_tokens")
        return {
            "ok": True,
            "config": self._config,
            "model": self._path,
            "route": self._route,
            "latency_ms": round(took * 1000),
            "content": message.get("content") or "",
            "reasoning": message.get("reasoning") or message.get("reasoning_content") or "",
            "finish_reason": choice.get("finish_reason"),
            "usage": usage,
            "completion_tokens": tokens,
            "tok_s": round(tokens / took, 1) if tokens and tokens >= 8 and took > 0 else None,
            "error": None,
        }

    def chunks(self) -> Iterator[bytes]:
        """Yield event-stream bytes; closing the iterator closes the model's connection."""
        parts: queue.Queue[bytes | None] = queue.Queue(maxsize=64)
        closed = threading.Event()

        def pump() -> None:
            try:
                while not closed.is_set() and (chunk := self._response.read1(4096)):
                    while not closed.is_set():
                        try:
                            parts.put(chunk, timeout=1)
                            break
                        except queue.Full:
                            continue
            except (OSError, ValueError, AttributeError):
                pass
            while not closed.is_set():
                try:
                    parts.put(None, timeout=1)
                    return
                except queue.Full:
                    continue

        pump_thread = threading.Thread(target=pump, name="local-llm-chat-stream", daemon=True)
        pump_thread.start()
        state, tail, done = "cancelled", b"", False
        try:
            yield b"data: " + json.dumps({"route": self._route}).encode() + b"\n\n"
            while True:
                try:
                    chunk = parts.get(timeout=_KEEP_ALIVE_S)
                except queue.Empty:
                    yield b": keep-alive\n\n"
                    continue
                if chunk is None:
                    break
                lines = (tail + chunk).split(b"\n")
                tail = lines.pop()[-128:]
                done = done or any(line.rstrip(b"\r") == b"data: [DONE]" for line in lines)
                yield chunk
            state = "completed" if done else "truncated"
            if not done:
                yield b"\n\n" + _TRUNCATED
        finally:
            closed.set()
            # Shut down the underlying socket first so a blocked read1() releases BufferedReader before close().
            if _shutdown_response_socket(self._response):
                pump_thread.join(timeout=0.5)
            self._response.close()
            self._service._settle(self._message_id, state)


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


def _number(body: dict, name: str, low: float, high: float, *, whole: bool = False):
    value = body.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)) or not low <= value <= high:
        raise ApiError("request.invalid_body", f"{name} must be between {low} and {high}", field=name)
    return value
