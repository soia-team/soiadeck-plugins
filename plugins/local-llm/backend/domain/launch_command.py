"""Turn one launch configuration into an argument list."""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Iterator

_THINKING_OFF = '{"enable_thinking":false}'
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
_SHELL_SYNTAX = frozenset("();<>|&")
# They would interpret a second command line that nothing here has looked at.
_INTERPRET_COMMANDS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "csh", "tcsh", "fish", "env"})
_COMMAND_STRING = re.compile(r"-[a-zA-Z]*[cS][a-zA-Z]*\Z")
_TRUST_FLAG = "--trust-remote-code"
_MODEL_FLAGS = ("--model", "--draft-model")
_DIRECTORY_FLAG = "--model-dir"
NO_CACHE, CACHE_DIRECTORY, CACHE_LIMIT = "--no-cache", "--paged-ssd-cache-dir", "--paged-ssd-cache-max-size"
# With the fewest characters that omlx still takes for each of them.
_CACHE_FLAGS = {NO_CACHE: len("--no-c"), CACHE_DIRECTORY: len(CACHE_DIRECTORY) - 2, CACHE_LIMIT: len(CACHE_LIMIT) - 7}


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
    if any(
        os.path.basename(token) in _INTERPRET_COMMANDS and (index == 0 or _COMMAND_STRING.match(following))
        for index, (token, following) in enumerate(zip(tokens, [*tokens[1:], ""], strict=True))
    ):
        raise UnsupportedCommandError("a shell")
    argv = [expand_user(token) for token in tokens]
    if entry.get("engine") == "omlx" or serves_a_directory(argv):
        for index, before, value in list(_directory_values(argv, shared=True)):
            parts = [part.strip() for part in value.split(",")]
            if any(part.startswith("~") for part in parts):
                argv[index] = before + ",".join(map(expand_user, parts))
    return extra, argv


def _option(token: str) -> tuple[str, str | None]:
    name, equals, value = token.partition("=")
    return name.replace("_", "-").lower(), value if equals else None


def _means(name: str, flag: str) -> bool:
    """Inference servers accept any unambiguous beginning of an option as that option."""
    return len(name) >= 4 and flag.startswith(name)


def runs_model_code(argv: list[str]) -> bool:
    """Whether these final arguments could let a model run its own code; doubtful spellings count."""
    return any(
        _means(_option(token)[0], _TRUST_FLAG) or _TRUST_FLAG[2:] in token.replace("_", "-").lower() for token in argv[1:]
    )


def model_arguments(argv: list[str]) -> list[str]:
    """Every model the arguments name, however the option is written; the last one usually wins."""
    found = []
    # ``python -m module`` names a program, not a model.
    first = 3 if os.path.basename(argv[0]).startswith("python") and argv[1:2] == ["-m"] else 1
    for index in range(first, len(argv)):
        name, value = _option(argv[index])
        if name == "-m" or name.startswith(_MODEL_FLAGS) or any(_means(name, flag) for flag in _MODEL_FLAGS):
            found.append(value if value is not None else "".join(argv[index + 1 : index + 2]))
    return found


def serves_a_directory(argv: list[str]) -> bool:
    """omlx loads any model of its directories on request, not only the one that was started."""
    return any(os.path.basename(token) == "omlx" for token in argv[:4])


def offers_hub_cache(argv: list[str]) -> bool:
    """omlx lets this option win over the environment, so it cannot be switched off there."""
    return any(len(name) >= 6 and "--hf-cache".startswith(name) for name, _value in map(_option, argv))


def cache_options(argv: list[str]) -> set[str]:
    """Which of omlx's disk cache options a command already uses, however they are shortened."""
    names = [name for name, _value in map(_option, argv)]
    return {flag for flag, shortest in _CACHE_FLAGS.items() if any(len(n) >= shortest and flag.startswith(n) for n in names)}


def names_settings_directory(argv: list[str]) -> bool:
    return any(len(name) >= 3 and "--base-path".startswith(name) for name, _value in map(_option, argv))


def _directory_values(argv: list[str], *, shared: bool) -> Iterator[tuple[int, str, str]]:
    """Each directory value: where it stands, what precedes it in the same argument, and itself."""
    # Only a shared server also takes ``--model`` as short for it.
    shortest = len("--mo") if shared else len("--model-d")
    for index, token in enumerate(argv):
        name, value = _option(token)
        if len(name) < shortest or not _DIRECTORY_FLAG.startswith(name):
            continue
        if value is not None:
            yield index, token[: len(token) - len(value)], value
        elif index + 1 < len(argv):
            yield index + 1, "", argv[index + 1]


def model_directories(argv: list[str], *, shared: bool) -> list[str]:
    """Directories a server is told to offer.

    Recent versions of omlx split the value at commas, earlier ones take it whole; both readings count.
    """
    found = []
    for _index, _before, value in _directory_values(argv, shared=shared):
        parts = [part for part in map(str.strip, value.split(",")) if part]
        if parts:
            found += [value, *(part for part in parts if part != value)]
    return found
