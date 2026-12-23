from __future__ import annotations

import os

from ..runtime_context import expand_user


def normalize_model_path(path):
    if not path:
        return None
    return os.path.normpath(expand_user(str(path)))


def real_model_path(path):
    if not path:
        return None
    try:
        return os.path.normcase(os.path.realpath(expand_user(str(path))))
    except (OSError, ValueError):
        return os.path.normcase(normalize_model_path(str(path)))


def model_path_keys(path):
    if not path:
        return []
    keys = [normalize_model_path(str(path))]
    real = real_model_path(str(path))
    if real and real not in keys:
        keys.append(real)
    return keys
