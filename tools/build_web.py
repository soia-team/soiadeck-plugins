#!/usr/bin/env python3
"""Build plugin UIs into web/dist with the shared components of a SoiaDeck checkout.

Each plugin's web/host-sdk.lock.json pins the host SDK content digest (falling back to
host_commit for legacy locks), so unrelated commits in the host repo do not break builds.
`--update-lock` records the checkout's current commit and SDK digest.
"""

from __future__ import annotations

import argparse
import hashlib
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
    read_lock_doc,
    source_digest,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
HOST_BUILD_SCRIPT = "packages/ts/soiadeck-plugin-ui-runtime-ts/bundler/build-plugin-web.mjs"
HOST_SDK_INPUTS = (
    "packages/ts",
    "apps/web/vite.plugin-frame.config.ts",
    "apps/web/package.json",
    "apps/web/src/app/i18n",
    "tools/dev/export_home_i18n.py",
    "pnpm-lock.yaml",
)


def _git(host: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(host), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def host_sdk_digest(host: Path) -> str:
    """Compute a deterministic digest of the host SDK inputs that affect plugin web bundles."""
    tree = _git(host, "ls-tree", "-r", "HEAD", "--", *HOST_SDK_INPUTS)
    if not tree:
        raise ValueError("--host-repo does not contain the expected host SDK inputs")
    return f"sha256:{hashlib.sha256((tree + '\n').encode('utf-8')).hexdigest()}"


def _discover_web_plugins(repo_root: Path) -> list[Path]:
    plugins_dir = repo_root / "plugins"
    if not plugins_dir.is_dir():
        return []
    return [
        child
        for child in sorted(plugins_dir.iterdir())
        if child.is_dir() and (child / "web" / "src" / "index.ts").is_file()
    ]


def build(plugin_dir: Path, host: Path, update_lock: bool) -> None:
    web = plugin_dir / "web"
    if not (web / "src" / "index.ts").is_file():
        raise ValueError(f"{plugin_dir.name} has no web/src/index.ts")
    script = host / HOST_BUILD_SCRIPT
    if not script.is_file():
        raise ValueError("--host-repo does not contain the plugin UI build script")
    if _git(host, "status", "--porcelain", "--", *HOST_SDK_INPUTS):
        raise ValueError("host checkout has uncommitted changes in SDK build inputs")
    head = _git(host, "rev-parse", "HEAD")
    sdk_digest = host_sdk_digest(host)
    if update_lock:
        lock = {"schema": LOCK_SCHEMA, "host_commit": head, "sdk_digest": sdk_digest}
        (web / LOCK_NAME).write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    else:
        lock = read_lock_doc(plugin_dir)
        locked_digest = lock.get("sdk_digest")
        if locked_digest is not None:
            if locked_digest != sdk_digest:
                raise ValueError(
                    f"host SDK inputs changed ({sdk_digest}), web/{LOCK_NAME} pins {locked_digest}; "
                    "re-run with --update-lock after verifying compatibility"
                )
        elif lock["host_commit"] != head:
            raise ValueError(
                f"host checkout is at {head}, web/{LOCK_NAME} pins {lock['host_commit']}; "
                "re-run with --update-lock to record sdk_digest"
            )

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
        "sdk_digest": sdk_digest,
        "files": dist_digests(plugin_dir),
    }
    (web / "dist" / BUILD_INFO).write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
    for name, digest in info["files"].items():
        print(f"{digest}  {plugin_dir.name}/web/dist/{name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build SoiaDeck plugin UIs.")
    parser.add_argument("--plugin", type=Path, help="Path to plugin source directory (omit or use --all for all web plugins)")
    parser.add_argument("--all", action="store_true", help="Build all web plugins under plugins/")
    parser.add_argument("--host-repo", type=Path, required=True, help="Path to a SoiaDeck checkout")
    parser.add_argument("--update-lock", action="store_true", help="Pin the checkout's current commit and SDK digest")
    args = parser.parse_args(argv)
    targets = [args.plugin.resolve()] if args.plugin else _discover_web_plugins(REPO_ROOT)
    if not targets:
        print("ERROR: no web plugins found", file=sys.stderr)
        return 1
    host = args.host_repo.resolve()
    try:
        for target in targets:
            build(target, host, args.update_lock)
    except (ValueError, subprocess.CalledProcessError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
