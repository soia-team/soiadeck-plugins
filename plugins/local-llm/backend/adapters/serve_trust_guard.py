"""Refuse to run a model's own code without a permission for exactly that content."""

from __future__ import annotations

import os

from ..domain.launch_command import (
    model_arguments,
    model_directories,
    names_settings_directory,
    offers_hub_cache,
    runs_model_code,
    serves_a_directory,
)
from ..domain.trust_remote_code import digests_match, is_valid_code_digest
from ..ports.model_code_digest import ModelCodeDigestError
from ..runtime_context import expand_user
from .declared_code import (
    CodeFileNotAllowedError,
    ConfigUnreadableError,
    declared_code_file,
    models_below,
)
from .model_code_digest import compute_model_code_digest
from .persistence.model_repository import get_trust_remote_code_map

_PREFIX = "security.trust_remote_code_"
_MESSAGES = {
    "unverified": "It cannot be determined which models this command may load",
    "not_authorized": "This model may not run its own code until it is confirmed",
    "path_mismatch": "The command names a model other than the confirmed one",
    "digest_missing": "The permission has no content digest",
    "digest_unreadable": "The model's files cannot be checked",
    "digest_mismatch": "The model's files changed after they were confirmed",
    "config_unreadable": "config.json cannot be read, so it is unknown whether the model runs its own code",
    "file_not_allowed": "The model names a code file that cannot be checked, so it may not run",
    "model_not_local": "The command names a model that is not on this computer",
    "model_not_named": "The command names no model, so the server would load whatever a request asks for",
    "engine_settings": "The command names the engine's settings directory, which the plugin chooses itself",
    "hub_cache": "The command also offers models from the Hugging Face cache, which are not checked",
}


def _refusal(kind: str, model: str) -> dict[str, object]:
    return {
        "error": _MESSAGES[kind],
        "code": _PREFIX + kind,
        "model": os.path.basename(model.rstrip("/")) if os.path.isabs(model) else model,
        "path": model,
        "requires_reconfirmation": True,
    }


def declaration_refusal(path: str) -> dict[str, object] | None:
    """A model whose declaration is unclear, or names an unchecked file, cannot be confirmed either."""
    try:
        declared_code_file(path)
    except ConfigUnreadableError:
        return _refusal("config_unreadable", path)
    except CodeFileNotAllowedError:
        return _refusal("file_not_allowed", path)
    return None


class ServeTrustGuardAdapter:
    def verify_model(
        self, path: str, *, flagged: bool = False, only_declared: bool = False
    ) -> dict[str, object] | None:
        """Whether this model may be loaded: every place that loads or switches models asks here.

        *only_declared* is for models that merely lie beside the one being started. One without
        a declaration does not stop the others; it is checked in full once it is asked for.
        """
        unclear = declaration_refusal(path)
        if unclear is not None:
            return unclear
        declared = declared_code_file(path) is not None
        if only_declared and not declared:
            return None
        # The store answers with an empty map when it cannot be read, which permits nothing.
        permission = (get_trust_remote_code_map() or {}).get(os.path.realpath(path))
        allowed = isinstance(permission, dict) and permission.get("enabled") is True
        if not allowed:
            return _refusal("not_authorized", path) if flagged or declared else None
        expected = permission.get("code_digest")
        if not is_valid_code_digest(expected):
            return _refusal("digest_missing", path)
        try:
            live = compute_model_code_digest(path)
        except (ModelCodeDigestError, OSError):
            return _refusal("digest_unreadable", path)
        return None if digests_match(expected, live) else _refusal("digest_mismatch", path)

    def verify_start_allowed(self, entry: dict, argv: list[str]) -> dict[str, object] | None:
        """Judge the arguments that will be executed, and every model they could make the program load."""
        path = expand_user(str(entry["path"]))
        flagged = entry.get("trust_remote_code") is True or runs_model_code(argv)
        refusal = self.verify_model(path, flagged=flagged)
        if refusal is not None:
            return refusal
        shared = entry.get("engine") == "omlx" or serves_a_directory(argv)
        directories = model_directories(argv, shared=shared)
        # The engine's own home is not the user's, so a name left with "~" leads elsewhere.
        if shared and (not directories or any(item.startswith("~") for item in directories)):
            return _refusal("unverified", path)
        if shared and offers_hub_cache(argv):
            return _refusal("hub_cache", path)
        if shared and names_settings_directory(argv):
            return _refusal("engine_settings", path)
        named = [] if shared else model_arguments(argv)
        canonical = os.path.realpath(path)
        if flagged and (not named or any(os.path.realpath(item) != canonical for item in named)):
            return _refusal("path_mismatch", path)
        if not shared and not named:
            return _refusal("model_not_named", path)
        for other in named:
            if not os.path.exists(other):
                return _refusal("model_not_local", other)
        beside = [model for folder in directories for model in models_below(folder)]
        for other, only_declared in (*((item, False) for item in named), *((item, True) for item in beside)):
            if os.path.realpath(other) != canonical:
                refusal = self.verify_model(other, only_declared=only_declared)
                if refusal is not None:
                    return refusal
        return None
