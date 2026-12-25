"""Host facts this process was given, and the environment it hands to children."""

from __future__ import annotations

import json
import logging
import os
import threading
import urllib.request
from pathlib import Path
from typing import Any

_LOG = logging.getLogger("local_llm.context")

CONTEXT_ENV = "PLUGIN_LOCAL_MODELS_CONTEXT"
_PASSTHROUGH_ENV = ("PATH", "LANG", "LC_ALL", "TMPDIR", "TERM")
_PROXY_ENV = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy")


class RuntimeContext:
    """The user's home, model directories and ports; replaced whole when the host pushes a new one."""

    def __init__(self, environ: dict[str, str]):
        self._lock = threading.Lock()
        self._environ = dict(environ)
        self.plugin_version = environ.get("PLUGIN_VERSION", "0.0.0")
        self.data_dir = Path(environ.get("PLUGIN_DATA_DIR") or ".").resolve()
        self.config_dir = Path(environ.get("PLUGIN_CONFIG_DIR") or self.data_dir).resolve()
        self.logs_dir = Path(environ.get("PLUGIN_LOGS_DIR") or self.data_dir / "logs").resolve()
        self.protected_ports = frozenset(
            int(item) for item in (environ.get("PLUGIN_PROTECTED_PORTS") or "").split(",") if item.strip().isdigit()
        )
        self._document: dict[str, Any] = {}
        self.update(_decode(environ.get(CONTEXT_ENV)))

    def update(self, document: object) -> bool:
        """Adopt a pushed context; a malformed one is ignored and the current one stays."""
        if not isinstance(document, dict) or not isinstance(document.get("user_home"), str):
            return False
        with self._lock:
            self._document = dict(document)
        env = self.env
        for key in _PROXY_ENV:
            if env.get(key):
                os.environ[key] = env[key]
            else:
                os.environ.pop(key, None)
        # The default opener reads the proxy settings once, when it is built.
        urllib.request.install_opener(urllib.request.build_opener())
        return True

    @property
    def available(self) -> bool:
        return bool(self._document)

    @property
    def env(self) -> dict[str, str]:
        raw = self._document.get("env")
        return {k: v for k, v in raw.items() if isinstance(v, str)} if isinstance(raw, dict) else {}

    @property
    def user_home(self) -> str:
        return str(self._document.get("user_home") or self.data_dir)

    @property
    def models_dirs(self) -> list[str]:
        raw = self._document.get("models_dirs")
        return [item for item in raw if isinstance(item, str) and item] if isinstance(raw, list) else []

    @property
    def gateway_port(self) -> int | None:
        return _port(self._document.get("gateway_port"))

    @property
    def models_base_port(self) -> int | None:
        return _port(self._document.get("models_base_port"))

    @property
    def model_logs_dir(self) -> str | None:
        raw = self._document.get("model_logs_dir")
        return raw if isinstance(raw, str) and raw else None

    @property
    def models_conf(self) -> Path:
        return self.config_dir / "models.json"

    @property
    def mlx_venv(self) -> str:
        return self.env.get("MLX_VENV") or os.path.join(self.user_home, "mlx-env")

    def expand_user(self, path: str) -> str:
        """Expand ``~`` to the user's home; this process's own HOME is the plugin directory."""
        text = str(path)
        if text == "~":
            return self.user_home
        if text.startswith("~/"):
            return os.path.join(self.user_home, text[2:])
        return text

    def child_env(self, **extra: str) -> dict[str, str]:
        """Build a child environment without any plugin or host credential."""
        env = {key: self._environ[key] for key in _PASSTHROUGH_ENV if self._environ.get(key)}
        env.update(self.env)
        env["HOME"] = self.user_home
        env.update(extra)
        return env

    def gateway_env(self) -> dict[str, str]:
        """The gateway is part of the plugin and needs its places, but gets credentials over a pipe."""
        return self.child_env(**_gateway_values(self))


def _gateway_values(context: RuntimeContext) -> dict[str, str]:
    return {
        "PLUGIN_VERSION": context.plugin_version,
        "PLUGIN_DATA_DIR": str(context.data_dir),
        "PLUGIN_CONFIG_DIR": str(context.config_dir),
        "PLUGIN_LOGS_DIR": str(context.logs_dir),
        "PLUGIN_PROTECTED_PORTS": ",".join(map(str, sorted(context.protected_ports))),
        CONTEXT_ENV: json.dumps(context._document),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def _port(value: object) -> int | None:
    return value if type(value) is int and 0 < value < 65536 else None


def _decode(raw: str | None) -> object:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        _LOG.warning("local models context is not valid JSON")
        return None


_current: RuntimeContext | None = None


def install(context: RuntimeContext) -> RuntimeContext:
    global _current
    _current = context
    return context


def current() -> RuntimeContext:
    if _current is None:
        raise RuntimeError("runtime context is not installed")
    return _current


def expand_user(path: object) -> str:
    return current().expand_user(str(path))
