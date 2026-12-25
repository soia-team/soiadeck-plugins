"""Every declared write: check first, then run it as a task under the caller's key."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..adapters.gateway_credential import CredentialUnavailableError
from ..composition import Services
from ..dto.market_install_request import MarketInstallRequest
from ..errors import ApiError, credential_unavailable
from ..service.chat_service import Answer
from ..service.operations import request_digest

_MB = 1 << 20
_MODELS, _ENGINES, _GATEWAY = "models", "engines", "gateway"


@dataclass(frozen=True)
class Request:
    app: Services
    route: str
    body: dict[str, Any]
    key: str

    @property
    def digest(self) -> str:
        return request_digest(self.route, self.body)

    def text(self, name: str, *, required: bool = True, limit: int = 1024) -> str:
        value = self.body.get(name)
        if value is None and not required:
            return ""
        if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit or "\0" in value:
            raise ApiError("request.invalid_body", f"{name} is required", field=name)
        return value.strip()

    def names(self, name: str) -> list[str]:
        value = self.body.get(name, [])
        if not isinstance(value, list) or len(value) > 256 or not all(isinstance(item, str) for item in value):
            raise ApiError("request.invalid_body", f"{name} must be a list of names", field=name)
        return value

    def submit(self, kind: str, subject: str | None, group: str, params: dict, run) -> tuple[int, dict]:
        return self.app.operations.submit(
            kind, subject, key=self.key, digest=self.digest, group=group, params=params, run=run
        )


def model_start(request: Request):
    config, acknowledged = request.text("config"), request.names("acknowledged_models")
    reassign_port = request.body.get("reassign_port", False)
    if not isinstance(reassign_port, bool):
        raise ApiError("request.invalid_body", "reassign_port must be a boolean", field="reassign_port")
    request.app.serving.check_start(config, acknowledged, reassign_port=reassign_port)
    params: dict[str, Any] = {"config": config, "acknowledged_models": acknowledged}
    if reassign_port:
        params["reassign_port"] = True
    return request.submit("model_start", config, _MODELS, params, request.app.serving.start)


def model_stop(request: Request):
    config, expected = request.text("config"), request.text("runtime_generation")
    acknowledged = request.names("acknowledged_models")
    request.app.serving.check_stop(config, expected, acknowledged)
    params = {"config": config, "runtime_generation": expected, "acknowledged_models": acknowledged}
    return request.submit("model_stop", config, _MODELS, params, request.app.serving.stop)


def model_stop_all(request: Request):
    expected = request.text("runtime_generation")
    request.app.serving.check_stop_all(expected)
    params = {"runtime_generation": expected}
    return request.submit("model_stop_all", None, _MODELS, params, request.app.serving.stop_all)


def model_test(request: Request):
    app, config = request.app, request.text("config")
    if config not in app.serve.specs():
        raise ApiError("request.invalid_body", "No such launch configuration", field="config", reason="unknown_config")

    def run(_task):
        result = app.runtime.api_model_test(config)[1]
        app.usage.sample()
        return result

    return request.submit("model_test", config, f"test:{config}", {"config": config}, run)


def model_trust(request: Request):
    app = request.app
    target = app.trust.check(request.body)
    enabled = request.body["enabled"]

    def run():
        with app.serving.changing:
            return app.trust.apply(target, enabled=enabled, key=request.key)

    return app.operations.immediate("model_trust", target["name"], key=request.key, digest=request.digest, run=run)


def _engine(action: str):
    def handler(request: Request):
        name = request.text("name")
        request.app.engines.check(name, action)
        run = lambda _task: request.app.engines.run(name, action)  # noqa: E731
        return request.submit(f"engine_{action}", name, _ENGINES, {"name": name}, run)

    return handler


def venv_create(request: Request):
    path = request.app.engines.check_venv(request.text("path", required=False, limit=4096))
    return request.submit(
        "venv_create", None, _ENGINES, {"path": path}, lambda _task: request.app.engines.create_venv(path)
    )


def market_install(request: Request):
    wanted = MarketInstallRequest.parse(
        request.text("id"), request.text("source", required=False) or "hf", request.text("dir", limit=4096)
    )
    request.app.market_install.check(wanted)
    params = {"id": wanted.rid, "source": wanted.source, "dir": wanted.base}
    group = request.app.download_group(params)
    return request.submit("market_install", wanted.rid, group, params, request.app.download)


def market_uninstall(request: Request):
    name = request.text("name")
    request.app.market_uninstall.check(name)
    run = lambda _task: request.app.market_uninstall.run(name)  # noqa: E731
    return request.submit("market_uninstall", name, _MODELS, {"name": name}, run)


def market_cancel(request: Request):
    app, task_id = request.app, request.text("task_id")
    return app.operations.immediate(
        "market_cancel",
        task_id,
        key=request.key,
        digest=request.digest,
        run=lambda: app.market_install.cancel(task_id, app.operations),
    )


def _gateway(action: str):
    def handler(request: Request):
        gateway = request.app.gateway
        expected = request.text("runtime_generation")
        gateway.check(expected)
        params = {"runtime_generation": expected}
        return request.submit(f"gateway_{action}", None, _GATEWAY, params, getattr(gateway, action))

    return handler


def gateway_rebind(request: Request) -> tuple[int, dict]:
    return 200, {"ok": True, "action": "rebind", "bindings": request.app.gateway.bindings()}


def token_reveal(request: Request) -> tuple[int, dict]:
    """The only answer that carries the token; it is neither stored nor logged."""
    credential = request.app.gateway_credential
    try:
        return 200, {"token": credential.read(), "updated_at": credential.describe()["updated_at"]}
    except CredentialUnavailableError as exc:
        raise credential_unavailable(exc) from exc


def token_rotate(request: Request) -> tuple[int, dict]:
    credential = request.app.gateway_credential

    def run() -> dict:
        try:
            return {"updated_at": credential.rotate()}
        except (CredentialUnavailableError, OSError) as exc:
            raise credential_unavailable(exc) from exc

    return request.app.operations.immediate(
        "gateway_token_rotate", None, key=request.key, digest=request.digest, run=run
    )


def chat(request: Request) -> Answer:
    return request.app.chat.open(request.body)


@dataclass(frozen=True)
class Command:
    run: Callable[[Request], Any]
    body_limit: int = 2 * _MB
    keyed: bool = True


COMMANDS: dict[str, Command] = {
    "/models/start": Command(model_start),
    "/models/stop": Command(model_stop),
    "/models/stop-all": Command(model_stop_all),
    "/models/test": Command(model_test),
    "/models/trust-remote-code": Command(model_trust, body_limit=4096),
    "/engines/install": Command(_engine("install")),
    "/engines/uninstall": Command(_engine("uninstall")),
    "/engines/venv": Command(venv_create),
    "/market/install": Command(market_install),
    "/market/uninstall": Command(market_uninstall),
    "/market/cancel": Command(market_cancel),
    "/gateway/start": Command(_gateway("start")),
    "/gateway/stop": Command(_gateway("stop")),
    "/gateway/restart": Command(_gateway("restart")),
    "/gateway/rebind": Command(gateway_rebind, keyed=False),
    "/gateway/token/reveal": Command(token_reveal, body_limit=4096, keyed=False),
    "/gateway/token/rotate": Command(token_rotate, body_limit=4096),
    "/chat": Command(chat, keyed=False),
}


def execute(app: Services, command: Command, route: str, body: dict, key: str):
    """Answer a repeated key from the record before looking at the current state."""
    if app.lifecycle.role != "active":
        raise ApiError("dependency.provider_unhealthy", "The plugin is starting; try again", reason="not_active")
    request = Request(app, route, body, key)
    if command.keyed:
        row = app.operations.replay(key, request.digest)
        if row is not None:
            return app.operations.accepted(row, replayed=True) if row["listed"] else app.operations.stored_answer(row)
    return command.run(request)
