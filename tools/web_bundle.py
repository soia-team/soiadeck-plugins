"""Shared facts about a plugin's UI build: file names, the host lock and the source digest."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

WEB_ENTRY = "web/dist/index.js"
WEB_DIST_FILES = ("THIRD_PARTY_LICENSES.txt", "index.css", "index.js")
BUILD_INFO = "build-info.json"
RELEASED_BUILD_INFO = "released-build-info.json"
LOCK_NAME = "host-sdk.lock.json"
LOCK_SCHEMA = "soiadeck.plugin-host-sdk-lock/v1"
SHA256_DIGEST_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")


def read_lock_doc(plugin_dir: Path) -> dict[str, str]:
    """Return the validated host SDK lock document for this plugin's UI."""
    path = plugin_dir / "web" / LOCK_NAME
    if not path.is_file():
        raise ValueError(f"Missing web/{LOCK_NAME}")
    document = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict):
        raise ValueError(f"Invalid web/{LOCK_NAME}")
    commit = document.get("host_commit")
    if document.get("schema") != LOCK_SCHEMA or not re.fullmatch(r"[0-9a-f]{40}", str(commit)):
        raise ValueError(f"Invalid web/{LOCK_NAME}")
    result: dict[str, str] = {"schema": LOCK_SCHEMA, "host_commit": str(commit)}
    if "sdk_digest" in document:
        digest = document.get("sdk_digest")
        if not isinstance(digest, str) or not SHA256_DIGEST_PATTERN.fullmatch(digest):
            raise ValueError(f"Invalid sdk_digest in web/{LOCK_NAME}")
        result["sdk_digest"] = digest
    return result


def read_lock(plugin_dir: Path) -> str:
    """Return the host commit recorded in this plugin's UI lock."""
    return read_lock_doc(plugin_dir)["host_commit"]


def source_digest(plugin_dir: Path) -> str:
    """Digest of everything in this repository that decides the bytes of web/dist."""
    source = plugin_dir / "web" / "src"
    generated = source / "i18n" / "generated"
    files = [path for path in source.rglob("*") if path.is_file() and not path.is_relative_to(generated)]
    files = [path for path in files if path.name != ".DS_Store"]
    files.append(plugin_dir / "web" / LOCK_NAME)
    hasher = hashlib.sha256()
    for path in sorted(files, key=lambda item: item.relative_to(plugin_dir).as_posix()):
        relative = path.relative_to(plugin_dir).as_posix()
        hasher.update(f"{relative}:{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode("utf-8"))
    return f"sha256:{hasher.hexdigest()}"


def dist_digests(plugin_dir: Path) -> dict[str, str]:
    dist = plugin_dir / "web" / "dist"
    missing = [name for name in WEB_DIST_FILES if not (dist / name).is_file()]
    if missing:
        raise ValueError(f"web/dist is incomplete, run tools/build_web.py: {', '.join(missing)}")
    return {name: hashlib.sha256((dist / name).read_bytes()).hexdigest() for name in WEB_DIST_FILES}


def check_build(plugin_dir: Path) -> None:
    """Refuse a web/dist that was not built from the current sources."""
    info_path = plugin_dir / "web" / "dist" / BUILD_INFO
    if not info_path.is_file():
        raise ValueError(f"web/dist/{BUILD_INFO} is missing, run tools/build_web.py")
    info = json.loads(info_path.read_text(encoding="utf-8"))
    if info.get("source_digest") != source_digest(plugin_dir):
        raise ValueError("web/dist is stale: web sources changed after the build")
    if info.get("files") != dist_digests(plugin_dir):
        raise ValueError("web/dist was modified after the build")


def released_dist_digests(plugin_dir: Path) -> dict[str, str]:
    """Digests of the released web/dist, read from the committed copy of its build info.

    Build output is not committed, so a clean checkout checks a release against this copy. It
    must still describe the current web sources.
    """
    path = plugin_dir / "web" / RELEASED_BUILD_INFO
    if not path.is_file():
        raise ValueError(f"web/{RELEASED_BUILD_INFO} is missing, copy web/dist/{BUILD_INFO} of the released build")
    payload = path.read_bytes()
    info = json.loads(payload)
    files = info.get("files")
    if not isinstance(files, dict) or set(files) != set(WEB_DIST_FILES):
        raise ValueError(f"Invalid web/{RELEASED_BUILD_INFO}")
    if info.get("source_digest") != source_digest(plugin_dir):
        raise ValueError("web sources differ from the released build; raise the plugin version")
    digests = {f"web/dist/{name}": str(digest) for name, digest in files.items()}
    digests[f"web/dist/{BUILD_INFO}"] = hashlib.sha256(payload).hexdigest()
    return digests
