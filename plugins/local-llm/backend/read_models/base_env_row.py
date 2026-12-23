from __future__ import annotations

import re

from ..messages import say


def _brew_impact(brew_prefix: str | None) -> dict:
    if brew_prefix:
        return say("impact", "method.brew.impact", prefix=brew_prefix)
    return say("impact", "method.brew.impact_generic")


def _pip_note(venv: str, venv_ok: bool, can_make_venv: bool) -> dict:
    if venv_ok:
        return say("note", "method.pip.ready", path=venv)
    return say("note", "method.pip.can_create" if can_make_venv else "method.pip.no_python")


def method_rows(
    *,
    engine_meta,
    venv,
    venv_ok,
    can_make_venv,
    brew_tool,
    brew_prefix: str | None = None,
    include_pip: bool = True,
):
    rows = []
    if include_pip:
        rows.append(
            {
                "id": "pip",
                **say("name", "method.pip.name"),
                "ready": bool(venv_ok or can_make_venv),
                "covers": [
                    n for n, m in engine_meta.items() if m.get("manager") == "pip"
                ],
                **_pip_note(venv, venv_ok, can_make_venv),
                **say("impact", "method.pip.impact"),
            }
        )
    rows.append(
        {
            "id": "brew",
            **say("name", "method.brew.name"),
            "ready": brew_tool["installed"],
            "covers": [n for n, m in engine_meta.items() if m.get("manager") == "brew"],
            **(
                say("note", "method.brew.ready", version=brew_tool["version"])
                if brew_tool["installed"]
                else say("note", "method.brew.missing")
            ),
            **_brew_impact(brew_prefix),
        }
    )
    return rows


def summary(methods, blocked):
    ready = [m for m in methods if m["ready"]]
    if not ready:
        return say("summary", "methods.none")
    names = ", ".join(m["name"] for m in ready)
    if blocked:
        return say("summary", "methods.partly", methods=names, count=len(blocked))
    return say("summary", "methods.ready", methods=names)


def package_rows(installed):
    return [{"name": name, "version": installed[name]} for name in sorted(installed)]


def normalize_package_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()
