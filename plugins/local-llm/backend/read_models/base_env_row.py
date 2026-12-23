from __future__ import annotations

import re


def _brew_impact(brew_prefix: str | None) -> str:
    if brew_prefix:
        return f"写 {brew_prefix}，不需要管理员密码"
    return "通过 Homebrew 安装，不需要管理员密码"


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
                "name": "pip（Python 环境）",
                "ready": bool(venv_ok or can_make_venv),
                "covers": [
                    n for n, m in engine_meta.items() if m.get("manager") == "pip"
                ],
                "note": (
                    f"环境就绪：{venv}"
                    if venv_ok
                    else (
                        "还没有环境，可以现建一个（需要你指定位置）"
                        if can_make_venv
                        else "没有可用的 python3，或者它缺 venv 模块"
                    )
                ),
                "impact": "只写一个目录，删掉即干净",
            }
        )
    rows.append(
        {
            "id": "brew",
            "name": "Homebrew",
            "ready": brew_tool["installed"],
            "covers": [n for n, m in engine_meta.items() if m.get("manager") == "brew"],
            "note": (
                f"已就绪：{brew_tool['version']}"
                if brew_tool["installed"]
                else "没装。装它需要管理员密码、会改系统目录，**管理台不代劳**——"
                "brew.sh 上有一行命令，装完回来这里就能一键装引擎了"
            ),
            "impact": _brew_impact(brew_prefix),
        }
    )
    return rows


def summary(methods, blocked):
    ready = [m for m in methods if m["ready"]]
    if not ready:
        return (
            "这台机器现在一种装法都没有。先装 Homebrew（brew.sh）"
            "或者一个带 venv 的 python3，装完回来就能一键装引擎。"
        )
    text = "这台机器可以用 " + "、".join(mm["name"] for mm in ready) + " 装引擎"
    if blocked:
        text += f"；还有 {len(blocked)} 个引擎因为缺装法暂时装不了"
    return text


def package_rows(installed):
    return [{"name": name, "version": installed[name]} for name in sorted(installed)]


def normalize_package_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()
