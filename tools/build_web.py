#!/usr/bin/env python3
"""Build a plugin's UI into web/dist with the shared components of a SoiaDeck checkout.

The checkout must be at the commit recorded in the plugin's web/host-sdk.lock.json, with its
JavaScript dependencies installed. `--update-lock` records the checkout's current commit.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

from web_bundle import (
    BUILD_INFO,
    LOCK_NAME,
    LOCK_SCHEMA,
    WEB_DIST_FILES,
    dist_digests,
    read_lock,
    source_digest,
)

HOST_BUILD_SCRIPT = "packages/ts/soiadeck-plugin-ui-runtime-ts/bundler/build-plugin-web.mjs"
HOST_INPUTS = ("apps/web", "packages", "tools/dev", "themes", "pnpm-lock.yaml")


def _git(host: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(host), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def build(plugin_dir: Path, host: Path, update_lock: bool) -> None:
    web = plugin_dir / "web"
    if not (web / "src" / "index.ts").is_file():
        raise ValueError(f"{plugin_dir.name} has no web/src/index.ts")
    script = host / HOST_BUILD_SCRIPT
    if not script.is_file():
        raise ValueError("--host-repo does not contain the plugin UI build script")
    if _git(host, "status", "--porcelain", "--", *HOST_INPUTS):
        raise ValueError("host checkout has uncommitted changes in build inputs")
    head = _git(host, "rev-parse", "HEAD")
    if update_lock:
        lock = {"schema": LOCK_SCHEMA, "host_commit": head}
        (web / LOCK_NAME).write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    elif read_lock(plugin_dir) != head:
        raise ValueError(f"host checkout is at {head}, web/{LOCK_NAME} pins {read_lock(plugin_dir)}")

    subprocess.run(
        ["node", str(script), "--plugin-id", plugin_dir.name, "--web", str(web)], check=True
    )
    for name in WEB_DIST_FILES:
        payload = (web / "dist" / name).read_bytes()
        for local in (host, plugin_dir, Path.home()):
            if str(local).encode("utf-8") in payload:
                raise ValueError(f"web/dist/{name} contains a local path")
    info = {
        "source_digest": source_digest(plugin_dir),
        "host_commit": head,
        "files": dist_digests(plugin_dir),
    }
    (web / "dist" / BUILD_INFO).write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    for name, digest in info["files"].items():
        print(f"{digest}  web/dist/{name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a SoiaDeck plugin UI.")
    parser.add_argument("--plugin", type=Path, required=True, help="Path to plugin source directory")
    parser.add_argument("--host-repo", type=Path, required=True, help="Path to a SoiaDeck checkout")
    parser.add_argument("--update-lock", action="store_true", help="Pin the checkout's current commit")
    args = parser.parse_args(argv)
    try:
        build(args.plugin.resolve(), args.host_repo.resolve(), args.update_lock)
    except (ValueError, subprocess.CalledProcessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
