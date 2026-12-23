"""Every declared interface and what it calls."""

from __future__ import annotations

from collections.abc import Callable

from ..adapters.gateway_credential import CredentialUnavailableError
from ..adapters.persistence.backups import list_backups
from ..adapters.platform_control import PlatformUnavailableError
from ..composition import Services
from ..domain.trust_remote_code import is_valid_single_model_name
from ..dto.market_detail_request import MarketDetailRequest
from ..dto.market_search_request import MarketSearchRequest
from ..errors import ApiError, credential_unavailable
from ..redaction import redact
from ..service.directory_probe import probe_directories
from ..service.log_service import check_since, list_logs, read_log
from ..view_models.market_task_options import task_options
from .query import Query

PREFIX = "/api/plugins/local-llm"
_MAX_HISTORY_HOURS = 24 * 180
_MAX_HISTORY_MODELS = 100
_MAX_PROBE_DIRS = 32

Handler = Callable[[Services, Query], dict]


def _not_found(resource: str, name: str) -> ApiError:
    return ApiError("resource.not_found", f"No such {resource}", resource=resource, name=name)


def _history_or_503(document: dict) -> dict:
    if "error" in document:
        raise ApiError("storage.control_unavailable", "The history database cannot be read", reason=document["error"])
    return document


def models(app: Services, query: Query) -> dict:
    return app.catalog.models(refresh=query.flag("refresh"))


def model_detail(app: Services, query: Query) -> dict:
    name = query.required("name")
    detail = app.catalog.detail(name, refresh=query.flag("refresh"))
    if detail is None:
        raise _not_found("model", name)
    return detail


def trust_audit(app: Services, query: Query) -> dict:
    name = query.text("name")
    if name and not is_valid_single_model_name(name):
        raise ApiError("request.invalid_query", "name is not a model name", field="name")
    limit = query.integer("limit", 20, low=1, high=100)
    try:
        records = app.platform.trust_records(model_name=name or None, limit=limit)
    except PlatformUnavailableError as exc:
        raise ApiError("storage.control_unavailable", "The audit log cannot be read", reason=str(exc)) from exc
    return {"records": records, "count": len(records), "source": "platform_audit"}


def services(app: Services, _query: Query) -> dict:
    return {"services": app.catalog.services()}


def history_model(app: Services, query: Query) -> dict:
    hours = query.number("hours", 24, low=0.01, high=_MAX_HISTORY_HOURS)
    return _history_or_503(app.store.history_model(query.required("model"), hours=hours))


def history_models(app: Services, query: Query) -> dict:
    names = [item.strip() for item in query.text("names", limit=32768).split(",") if item.strip()]
    if len(names) > _MAX_HISTORY_MODELS:
        raise ApiError(
            "request.invalid_query", f"At most {_MAX_HISTORY_MODELS} names", field="names", max=_MAX_HISTORY_MODELS
        )
    return {"series": app.store.models_tok_series(names)}


def engines(app: Services, query: Query) -> dict:
    return app.engines.engines(refresh=query.flag("refresh"))


def engines_base(app: Services, _query: Query) -> dict:
    return app.base_env.base_env()


def engine_plan(app: Services, query: Query) -> dict:
    name = query.required("name")
    status, plan = app.engines.plan(name, query.choice("action", ("install", "uninstall"), "install"))
    if status == 200:
        return plan
    reason = plan["error"]
    if reason == "provider.engine.unknown":
        raise ApiError(
            "request.invalid_query", "Unknown engine", field="name", reason=reason, allowed=plan.get("allowed")
        )
    raise ApiError("conflict.capability_unavailable", "The engine cannot take this action now", reason=reason)


def market_machine(app: Services, _query: Query) -> dict:
    return app.market_machine.machine()


def market_search(app: Services, query: Query) -> dict:
    request = MarketSearchRequest.parse(
        query.text("q"),
        query.text("source", "all"),
        query.text("fmt", "mlx" if app.hardware.is_apple_silicon() else "gguf"),
        query.text("sort", "downloads"),
        query.text("limit", "30"),
        query.text("task"),
        query.text("quant"),
        query.text("fit"),
        query.text("page", "1"),
        fit_labels=[label for _limit, label in app.fit.tiers],
    )
    return app.market_search.search(request)


def market_model(app: Services, query: Query) -> dict:
    return app.market_detail.detail(MarketDetailRequest.parse(query.required("id"), query.text("source", "hf")))


def market_tasks(app: Services, _query: Query) -> dict:
    return app.market_install.tasks()[1]


def market_tasks_list(_app: Services, _query: Query) -> dict:
    return task_options()


def operation(app: Services, operation_id: str) -> dict:
    row = app.operations.get(operation_id)
    if row is None:
        raise _not_found("operation", operation_id)
    return row


def operations(app: Services, query: Query) -> dict:
    limit = query.integer("limit", 20, low=1, high=100)
    rows = app.operations.recent(active=query.flag("active"), limit=limit)
    return {"operations": rows, "count": len(rows)}


def chat_capabilities(app: Services, query: Query) -> dict:
    return app.chat.capabilities(query.required("model"))


def logs(_app: Services, query: Query) -> dict:
    return list_logs(query.text("model"))


def log_content(_app: Services, query: Query) -> dict:
    return read_log(
        name=query.text("name", limit=1024),
        model=query.text("model"),
        lines=query.integer("lines", 200, low=1, high=1000),
        level=query.choice("level", ("", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"), ""),
        since=check_since(query.text("since", limit=40)),
        grep=query.text("grep", limit=256),
        cursor=query.text("cursor", limit=256),
    )


def gateway(app: Services, _query: Query) -> dict:
    return app.gateway.info()


def gateway_token(app: Services, _query: Query) -> dict:
    """Describe the token; the token itself is only in the answer of the reveal command."""
    try:
        return {**app.gateway_credential.describe(), "path_display": redact(app.gateway_credential.path)}
    except CredentialUnavailableError as exc:
        raise credential_unavailable(exc) from exc


def backups(app: Services, _query: Query) -> dict:
    return {"backups": list_backups(app.context.data_dir / "backups")}


GET_ROUTES: dict[str, Handler] = {
    f"{PREFIX}/operations": operations,
    f"{PREFIX}/chat/caps": chat_capabilities,
    f"{PREFIX}/logs": logs,
    f"{PREFIX}/logs/content": log_content,
    f"{PREFIX}/backups": backups,
    f"{PREFIX}/gateway": gateway,
    f"{PREFIX}/gateway/token": gateway_token,
    f"{PREFIX}/models": models,
    f"{PREFIX}/models/detail": model_detail,
    f"{PREFIX}/models/trust-remote-code/audit": trust_audit,
    f"{PREFIX}/services": services,
    f"{PREFIX}/history/model": history_model,
    f"{PREFIX}/history/models": history_models,
    f"{PREFIX}/engines": engines,
    f"{PREFIX}/engines/base": engines_base,
    f"{PREFIX}/engines/plan": engine_plan,
    f"{PREFIX}/market/machine": market_machine,
    f"{PREFIX}/market/search": market_search,
    f"{PREFIX}/market/model": market_model,
    f"{PREFIX}/market/tasks": market_tasks,
    f"{PREFIX}/market/tasks-list": market_tasks_list,
}


# The host proxy never forwards these paths; only the host itself can reach them.


def internal_health(app: Services, _query: Query) -> dict:
    return {
        "ok": True,
        "status": "ok",
        "plugin_version": app.context.plugin_version,
        **app.lifecycle.report(),
        "gateway_streams": app.gateway.streams(),
        "active_work": app.active_work(),
        "storage_error": app.store.startup_error,
    }


def internal_endpoints(app: Services, _query: Query) -> dict:
    return app.catalog.endpoints(app.gateway_state())


def internal_summary(app: Services, query: Query) -> dict:
    bounds = {}
    for name in ("start_ms", "end_ms"):
        bounds[name] = query.integer(name, 0, low=0, high=1 << 53) if query.text(name) else None
    return app.catalog.summary(**bounds)


INTERNAL_GET_ROUTES: dict[str, Handler] = {
    "/_internal/health": internal_health,
    "/_internal/local-models/endpoints": internal_endpoints,
    "/_internal/local-models/configs": services,
    "/_internal/local-models/summary": internal_summary,
}


def internal_lifecycle(app: Services, body: dict) -> tuple[int, dict]:
    return app.lifecycle.handle(body.get("phase"), body.get("epoch"))


def internal_config(app: Services, body: dict) -> tuple[int, dict]:
    if "local_models_context" in body and app.context.update(body["local_models_context"]):
        app.engine_probe.invalidate_versions()
        app.gateway.context_changed(body["local_models_context"])
        if app.lifecycle.role == "active":
            app.catalog.models(refresh=True)
    return 200, {"ok": True}


def internal_dir_probe(_app: Services, body: dict) -> tuple[int, dict]:
    paths = body.get("dirs")
    if not isinstance(paths, list) or len(paths) > _MAX_PROBE_DIRS or not all(isinstance(p, str) for p in paths):
        raise ApiError("request.invalid_body", "dirs must be a list of paths", field="dirs")
    return 200, probe_directories(paths)


INTERNAL_POST_ROUTES: dict[str, Callable[[Services, dict], tuple[int, dict]]] = {
    "/_internal/lifecycle": internal_lifecycle,
    "/_internal/config": internal_config,
    "/_internal/local-models/dir-probe": internal_dir_probe,
}
