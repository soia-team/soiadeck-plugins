"""Turn one launch configuration into an argument list."""

from __future__ import annotations

import os
import re
import shlex

_THINKING_OFF = '{"enable_thinking":false}'
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_SHELL_SYNTAX = frozenset("();<>|&")


class UnsupportedCommandError(ValueError):
    """An edited command needs a shell, which the plugin does not use."""


def _template_arguments(entry: dict) -> list[str]:
    return ["--chat-template-args", _THINKING_OFF] if entry.get("supports_thinking") else []


def default_argv(entry: dict) -> list[str]:
    """Arguments built from the fields, so spaces in a path need no quoting."""
    path, port = str(entry["path"]), str(entry["port"])
    engine = entry.get("engine")
    if engine == "dflash":
        head = ["dflash", "serve", "--model", path, "--draft-model", str(entry.get("draft") or "")]
        return [*head, *_template_arguments(entry), "--host", "127.0.0.1", "--port", port]
    if engine == "omlx":
        parent = os.path.dirname(os.path.abspath(path))
        return ["omlx", "serve", "--model-dir", parent, "--port", port, "--headless"]
    trust = ["--trust-remote-code"] if entry.get("trust_remote_code") else []
    head = ["mlx_lm.server", "--model", path, "--port", port]
    return [*head, *_template_arguments(entry), *trust, "--decode-concurrency", "8"]


def default_text(entry: dict) -> str:
    """The same command as shown in models.json; its wording is compared, never executed."""
    path, port = entry["path"], entry["port"]
    template = f" --chat-template-args '{_THINKING_OFF}'" if entry.get("supports_thinking") else ""
    engine = entry.get("engine")
    if engine == "dflash":
        draft = entry.get("draft") or ""
        return f"dflash serve --model {path} --draft-model {draft}{template} --host 127.0.0.1 --port {port}"
    if engine == "omlx":
        parent = os.path.dirname(os.path.abspath(path))
        return f"omlx serve --model-dir {shlex.quote(parent)} --port {port} --headless"
    trust = " --trust-remote-code" if entry.get("trust_remote_code") else ""
    return f"mlx_lm.server --model {path} --port {port}{template}{trust} --decode-concurrency 8"


def launch_argv(entry: dict, expand_user) -> tuple[dict[str, str], list[str]]:
    """Return extra environment values and arguments; only an edited command is parsed."""
    command = str(entry.get("cmd") or "").strip()
    if not command or command == default_text(entry):
        return {}, default_argv(entry)
    if any(char in command for char in "$`\n"):
        raise UnsupportedCommandError("shell expansion")
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError as exc:
        raise UnsupportedCommandError("unbalanced quotes") from exc
    if any(token and set(token) <= _SHELL_SYNTAX for token in tokens):
        raise UnsupportedCommandError("shell operators")
    extra = {}
    while tokens and _ASSIGNMENT.match(tokens[0]):
        name, _, value = tokens.pop(0).partition("=")
        extra[name] = expand_user(value)
    if not tokens:
        raise UnsupportedCommandError("no program")
    return extra, [expand_user(token) for token in tokens]
