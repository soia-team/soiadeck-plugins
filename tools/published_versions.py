#!/usr/bin/env python3
"""Refuse to publish new content under a plugin version that has already been published."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

DIGEST_FIELDS = ("archive_sha256", "package_digest")
SIGNED_REFS = ("HEAD", "refs/remotes/origin/main")


def _git(repo_root: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ValueError(f"Published history is unavailable: git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout


def _ref_exists(repo_root: Path, ref: str) -> bool:
    probe = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", "--quiet", ref], capture_output=True, check=False
    )
    return probe.returncode == 0


def normalize_id(plugin_id: object) -> str:
    return str(plugin_id).strip().lower()


def normalize_version(version: object) -> str:
    return str(version).strip()


def normalize_digest(digest: object) -> str:
    return str(digest).strip().lower()


def _signing_commits(repo_root: Path) -> list[str]:
    """Every commit on a known ref that introduced a new signature."""
    refs = [ref for ref in SIGNED_REFS if _ref_exists(repo_root, ref)]
    if not refs:
        return []
    signed = any(
        _git(repo_root, "ls-tree", "-r", "--name-only", ref, "--", "registry.json.sig").strip() for ref in refs
    )
    # Full history, so a merge cannot hide a side. A merge that only takes one parent's signature lists no file.
    log = _git(
        repo_root, "log", "--full-history", "--diff-merges=c", "--name-only", "--format=%x00%H", *refs, "--",
        "registry.json.sig",
    )
    entries = [chunk.split() for chunk in log.split("\0")[1:]]
    commits = [entry[0] for entry in entries if len(entry) > 1]
    if signed and not commits:
        raise ValueError("Published history is unavailable: registry.json.sig exists but no signing commit was found")
    return commits


def published_versions(repo_root: Path) -> dict[tuple[str, str], dict[str, set[str]]]:
    """Map (plugin_id, version) to every digest it has carried in any signed index."""
    if _git(repo_root, "rev-parse", "--is-shallow-repository").strip() != "false":
        raise ValueError("Published history is unavailable: a full (non-shallow) clone is required")
    published: dict[tuple[str, str], dict[str, set[str]]] = {}
    # Only a commit that touches the signature published something; unsigned drafts do not count.
    # Commit order and dates are forgeable, so no publication outranks another.
    for commit in _signing_commits(repo_root):
        for plugin in json.loads(_git(repo_root, "show", f"{commit}:registry.json"))["plugins"]:
            for release in plugin["versions"]:
                key = (normalize_id(plugin["plugin_id"]), normalize_version(release["version"]))
                seen = published.setdefault(key, {})
                for name in DIGEST_FIELDS:
                    if name in release:
                        seen.setdefault(name, set()).add(normalize_digest(release[name]))
    return published


def check_publishable(
    published: dict[tuple[str, str], dict[str, set[str]]],
    plugin_id: str,
    version: str,
    digests: dict[str, object],
    *,
    required: tuple[str, ...] = DIGEST_FIELDS,
) -> None:
    """Raise when a published version would change content; new versions and re-signing pass."""
    before = published.get((normalize_id(plugin_id), normalize_version(version)))
    if before is None:
        return
    conflicting = [name for name in DIGEST_FIELDS if len(before.get(name, ())) > 1]
    if conflicting:
        raise ValueError(
            f"{plugin_id} {version} is already published with conflicting history ({', '.join(conflicting)}); "
            "raise the plugin version before publishing"
        )
    for name in required:
        if not str(digests.get(name) or "").strip():
            raise ValueError(
                f"{plugin_id} {version} is already published but the candidate has no {name} to compare; "
                "refusing to publish"
            )
    changed = [
        name
        for name in DIGEST_FIELDS
        if name in before and name in digests and normalize_digest(digests[name]) not in before[name]
    ]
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
