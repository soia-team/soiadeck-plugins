#!/usr/bin/env python3
"""Derive canonical registry.json from plugins/*/soiadeck-plugin.json."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = REPO_ROOT / "registry.json"
DEFAULT_TIMESTAMP = "2026-12-07T00:00:00Z"


def _load_existing_registry(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def build_plugins_catalog(repo_root: Path) -> list[dict[str, object]]:
    """Build sorted plugin entries from plugins/<id> directories."""
    plugins_dir = repo_root / "plugins"
    if not plugins_dir.is_dir():
        return []
    entries: list[dict[str, object]] = []
    for child in sorted(plugins_dir.iterdir()):
        if not child.is_dir():
            continue
        manifest_path = child / "soiadeck-plugin.json"
        if not manifest_path.is_file():
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        release_meta_path = child / "release-metadata.json"
        release_meta = json.loads(release_meta_path.read_text(encoding="utf-8")) if release_meta_path.is_file() else {}
        versions = release_meta.get("versions")
        if not isinstance(versions, list):
            raise ValueError(f"Plugin '{child.name}' is missing release-metadata.json versions")
        # An empty list keeps the source in the repository without offering it in the market.
        if not versions:
            continue
        entry: dict[str, object] = {
            "plugin_id": manifest["plugin_id"],
            "kind": manifest["kind"],
            "trust_tier": manifest["trust_tier"],
            "runtime": manifest["runtime"],
            "display_name_key": manifest["display_name_key"],
            "description_key": manifest["description_key"],
            "category": manifest["category"],
            "display_name": manifest["display_name"],
            "summary": manifest["summary"],
            "latest_version": versions[0]["version"],
            "versions": versions,
        }
        if "memory_limit_mb" in manifest:
            entry["memory_limit_mb"] = manifest["memory_limit_mb"]
        entries.append(entry)
    return entries


def build_registry(repo_root: Path) -> dict[str, object]:
    """Construct canonical registry payload preserving generated_at when catalog is unchanged."""
    existing = _load_existing_registry(repo_root / "registry.json")
    plugins = build_plugins_catalog(repo_root)
    generated_at = DEFAULT_TIMESTAMP if not plugins else datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if existing and existing.get("plugins") == plugins and isinstance(existing.get("generated_at"), str):
        generated_at = existing["generated_at"]
    return {
        "schema": "soiadeck.plugin-registry/v1",
        "registry_version": 1,
        "generated_at": generated_at,
        "publisher_keys_ref": "keys/official-publishers.json",
        "plugins": plugins,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate or verify canonical registry.json.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Write registry.json")
    mode.add_argument("--check", action="store_true", help="Check registry.json matches derived output")
    args = parser.parse_args(argv)

    payload = build_registry(REPO_ROOT)
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    if args.write:
        REGISTRY_PATH.write_text(rendered, encoding="utf-8")
        print(f"WROTE_REGISTRY: plugins={len(payload['plugins'])}")
        return 0

    if not REGISTRY_PATH.is_file():
        print("REGISTRY_CHECK_FAILED: registry.json does not exist", file=sys.stderr)
        return 1
    current = REGISTRY_PATH.read_text(encoding="utf-8")
    if current != rendered:
        print("REGISTRY_CHECK_FAILED: registry.json differs from generated catalog", file=sys.stderr)
        return 1
    print(f"REGISTRY_CHECK: OK plugins={len(payload['plugins'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
