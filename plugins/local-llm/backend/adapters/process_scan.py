from __future__ import annotations

import os
import re
import shlex
import subprocess

from ..runtime_context import current
from .engine_catalog import INFERENCE_LAUNCHERS

_PS_LINE = re.compile(r"\s*(\d+)\s+(.+?)\s*")


def process_arg(tokens, start, flags, required):
    found = []
    for index in range(start, len(tokens)):
        token = tokens[index]
        value = None
        if token in flags:
            if index + 1 >= len(tokens):
                return None, "uninstall.process_unclear"
            value = tokens[index + 1]
            next_index = index + 2
        else:
            next_index = index + 1
            for flag in flags:
                prefix = flag + "="
                if token.startswith(prefix):
                    value = token[len(prefix) :]
                    break
        if value is None:
            continue
        if not value:
            return None, "uninstall.process_unclear"
        if next_index < len(tokens) and not tokens[next_index].startswith("-"):
            return None, "uninstall.process_unclear"
        found.append(value)
    if len(found) > 1:
        return None, "uninstall.process_unclear"
    if not found:
        return (None, "uninstall.process_unclear") if required else (None, None)
    return found[0], None


def inference_args(command):
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return None, "uninstall.process_unclear"
    if not tokens:
        return None, None
    launcher = os.path.basename(tokens[0])
    start = None
    if launcher in INFERENCE_LAUNCHERS:
        start = 1
    elif launcher == "dflash" and len(tokens) > 1 and tokens[1] == "serve":
        start = 2
    elif launcher.startswith("python"):
        cursor = 1
        while cursor < len(tokens) and tokens[cursor] in ("-u", "-B", "-O", "-OO"):
            cursor += 1
        if (
            cursor + 1 < len(tokens)
            and tokens[cursor] == "-m"
            and tokens[cursor + 1] == "mlx_lm.server"
        ):
            start = cursor + 2
        elif cursor < len(tokens):
            script = os.path.basename(tokens[cursor])
            if script in INFERENCE_LAUNCHERS:
                start = cursor + 1
            elif (
                script == "dflash"
                and cursor + 1 < len(tokens)
                and tokens[cursor + 1] == "serve"
            ):
                start = cursor + 2
        if start is None:
            return None, None
    elif launcher in ("sh", "bash", "zsh", "env", "uv", "poetry", "conda", "arch"):
        markers = (
            "mlx_lm.server",
            "dflash serve",
            "llama-server",
            "omlx-server",
            "omlx ",
        )
        return (
            (None, "uninstall.process_unclear")
            if any(marker in command for marker in markers)
            else (None, None)
        )
    else:
        return None, None
    model, error = process_arg(tokens, start, ("--model", "-m"), True)
    if error:
        return None, error
    draft, error = process_arg(tokens, start, ("--draft-model",), False)
    if error:
        return None, error
    return {"model": model, "draft": draft}, None


def path_references_target(reference, target):
    return reference == target or reference.startswith(target + os.sep)


def checked_process_state(target):
    try:
        result = subprocess.run(
            ["ps", "axo", "pid=,command="],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            env=current().child_env(LC_ALL="C", LANG="C"),
        )
    except Exception:  # noqa: BLE001
        return "unknown", "uninstall.process_list_unreadable"
    if result.returncode != 0:
        return "unknown", "uninstall.process_list_unreadable"
    if not isinstance(result.stdout, str) or not isinstance(result.stderr, str):
        return "unknown", "uninstall.process_list_unreadable"
    if result.stderr.strip() or "\ufffd" in result.stdout:
        return "unknown", "uninstall.process_list_unreadable"

    references = []
    for line in result.stdout.splitlines():
        if "admin_server" in line:
            continue
        parsed = _PS_LINE.fullmatch(line)
        if not parsed:
            return "unknown", "uninstall.process_list_unreadable"
        args, error = inference_args(parsed.group(2))
        if error:
            return "unknown", error
        if args is None:
            continue
        for role in ("model", "draft"):
            value = args.get(role)
            if value is None:
                continue
            if not os.path.isabs(value):
                return "unknown", "uninstall.process_unclear"
            try:
                real = os.path.realpath(value)
            except (OSError, ValueError):
                return "unknown", "uninstall.process_unclear"
            if not os.path.isabs(real):
                return "unknown", "uninstall.process_unclear"
            references.append((role, real))

    for role, reference in references:
        if path_references_target(reference, target):
            return ("referenced" if role == "draft" else "running"), None
    return "stopped", None


def aria2_state(path):
    errors = []
    try:
        for _root, dirs, files in os.walk(
            path, topdown=True, onerror=errors.append, followlinks=False
        ):
            if any(name.endswith(".aria2") for name in dirs + files):
                return True, "uninstall.marker_found"
    except OSError:
        return None, "uninstall.marker_unreadable"
    if errors:
        return None, "uninstall.marker_unreadable"
    return False, None


class ProcessScanAdapter:
    def checked_process_state(self, target):
        return checked_process_state(target)

    def aria2_state(self, path):
        return aria2_state(path)
