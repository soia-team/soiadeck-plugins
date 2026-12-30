#!/usr/bin/env python3
"""Refuse to publish new content under a plugin version that has already been published."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

DIGEST_FIELDS = ("archive_sha256", "package_digest")


def _git(repo_root: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ValueError(f"Published history is unavailable: git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def published_versions(repo_root: Path) -> dict[tuple[str, str], dict[str, str]]:
    """Map (plugin_id, version) to the digests it first carried in a signed index."""
    if _git(repo_root, "rev-parse", "--is-shallow-repository").strip() != "false":
        raise ValueError("Published history is unavailable: a full (non-shallow) clone is required")
    published: dict[tuple[str, str], dict[str, str]] = {}
    # Only a commit that touches the signature published something; unsigned drafts do not count.
    for commit in _git(repo_root, "log", "--reverse", "--format=%H", "--", "registry.json.sig").split():
        for plugin in json.loads(_git(repo_root, "show", f"{commit}:registry.json"))["plugins"]:
            for release in plugin["versions"]:
                key = (plugin["plugin_id"], release["version"])
                published.setdefault(key, {name: release[name] for name in DIGEST_FIELDS if name in release})
    return published


def check_publishable(
    published: dict[tuple[str, str], dict[str, str]],
    plugin_id: str,
    version: str,
    digests: dict[str, object],
) -> None:
    """Raise when a published version would change content; new versions and re-signing pass."""
    before = published.get((plugin_id, version), {})
    changed = [name for name in DIGEST_FIELDS if name in before and name in digests and digests[name] != before[name]]
    if changed:
        raise ValueError(
            f"{plugin_id} {version} is already published with different content ({', '.join(changed)}); "
            "raise the plugin version before publishing"
        )


def check_index(repo_root: Path, plugins: list[dict[str, object]]) -> None:
    """Check every version listed in an index against the published history."""
    published = published_versions(repo_root)
    for plugin in plugins:
        for release in plugin["versions"]:  # type: ignore[attr-defined]
            check_publishable(published, str(plugin["plugin_id"]), release["version"], release)
