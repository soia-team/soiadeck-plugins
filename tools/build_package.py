#!/usr/bin/env python3
"""Deterministic unsigned plugin packager for soia-team/soiadeck-plugins."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
EXCLUDED_TOP_DIRS = {"tests", "__pycache__", ".pytest_cache"}
EXCLUDED_FILENAMES = {".DS_Store", "checksums.txt", "signed-inventory.json", "release-metadata.json"}
FORBIDDEN_SUFFIXES = (".zip", ".key", ".pem", ".priv", ".p8", ".pyc", ".pyo")


def canonical_manifest_digest(manifest: dict[str, object]) -> str:
    """Compute canonical SHA-256 hex digest matching SoiaDeck host staging."""
    encoded = json.dumps(
        dict(manifest),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compute_package_digest(file_digests: dict[str, str]) -> str:
    """Compute canonical tree digest matching SoiaDeck host staging."""
    hasher = hashlib.sha256()
    for rel_path in sorted(file_digests):
        hasher.update(f"{rel_path}:{file_digests[rel_path]}\n".encode("utf-8"))
    return f"sha256:{hasher.hexdigest()}"


def _is_excluded(rel_parts: tuple[str, ...]) -> bool:
    if any(part in {"__pycache__", ".pytest_cache"} for part in rel_parts):
        return True
    if rel_parts[0] in EXCLUDED_TOP_DIRS:
        return True
    if rel_parts[-1] in EXCLUDED_FILENAMES:
        return True
    return False


def _collect_plugin_files(plugin_dir: Path) -> dict[str, bytes]:
    if not plugin_dir.is_dir():
        raise ValueError(f"Plugin directory does not exist: {plugin_dir}")
    resolved_root = plugin_dir.resolve()
    files: dict[str, bytes] = {}
    for root, dirs, names in os.walk(plugin_dir, followlinks=False):
        root_path = Path(root)
        dirs[:] = sorted(d for d in dirs if d not in {"__pycache__", ".pytest_cache"})
        for d in dirs:
            if (root_path / d).is_symlink():
                raise ValueError(f"Symlink directory is forbidden: {(root_path / d).relative_to(plugin_dir)}")
        for name in sorted(names):
            candidate = root_path / name
            if candidate.is_symlink():
                raise ValueError(f"Symlink file is forbidden: {candidate.relative_to(plugin_dir)}")
            rel = candidate.relative_to(plugin_dir)
            rel_posix = rel.as_posix()
            if _is_excluded(rel.parts):
                continue
            if candidate.suffix.lower() in FORBIDDEN_SUFFIXES:
                raise ValueError(f"Forbidden artifact file inside plugin source: {rel_posix}")
            if ".." in rel.parts or rel.is_absolute():
                raise ValueError(f"Unsafe relative path: {rel_posix}")
            resolved = candidate.resolve()
            if not resolved.is_relative_to(resolved_root):
                raise ValueError(f"Path escapes plugin root: {rel_posix}")
            files[rel_posix] = candidate.read_bytes()
    if "soiadeck-plugin.json" not in files:
        raise ValueError("Missing required root file: soiadeck-plugin.json")
    return dict(sorted(files.items()))


def _write_zip_entry(zf: zipfile.ZipFile, arcname: str, payload: bytes, executable: bool) -> None:
    info = zipfile.ZipInfo(filename=arcname, date_time=FIXED_ZIP_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    mode = 0o755 if executable else 0o644
    info.external_attr = (0o100000 | mode) << 16
    zf.writestr(info, payload)


def build_plugin_package(plugin_dir: Path, output_dir: Path) -> dict[str, object]:
    """Build deterministic unsigned zip, checksums.txt, signed-inventory.json, and .to-sign.json."""
    content_files = _collect_plugin_files(plugin_dir)
    manifest = json.loads(content_files["soiadeck-plugin.json"].decode("utf-8"))
    plugin_id = str(manifest.get("plugin_id", "")).strip()
    version = str(manifest.get("version", "")).strip()
    if not plugin_id or not version:
        raise ValueError("Manifest must declare non-empty plugin_id and version")
    if plugin_dir.name != plugin_id:
        raise ValueError(f"Directory name '{plugin_dir.name}' must match plugin_id '{plugin_id}'")

    file_digests = {
        rel_path: hashlib.sha256(payload).hexdigest()
        for rel_path, payload in sorted(content_files.items())
    }
    manifest_digest = f"sha256:{canonical_manifest_digest(manifest)}"
    package_digest = compute_package_digest(file_digests)

    checksums_text = "".join(f"{digest}  {rel_path}\n" for rel_path, digest in sorted(file_digests.items()))
    signed_inventory = {
        "schema": "soiadeck.plugin-signed-inventory/v1",
        "plugin_id": plugin_id,
        "version": version,
        "host_api": manifest["host_api"],
        "runtime": manifest["runtime"],
        "manifest_digest": manifest_digest,
        "package_digest": package_digest,
        "files": file_digests,
        "signing_status": "unsigned",
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    zip_path = output_dir / f"{plugin_id}-{version}.zip"
    to_sign_path = output_dir / f"{plugin_id}-{version}.to-sign.json"

    with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rel_path, payload in sorted(content_files.items()):
            _write_zip_entry(zf, rel_path, payload, executable=rel_path.endswith(".sh"))
        _write_zip_entry(zf, "checksums.txt", checksums_text.encode("utf-8"), executable=False)
        inventory_bytes = (json.dumps(signed_inventory, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        _write_zip_entry(zf, "signed-inventory.json", inventory_bytes, executable=False)

    archive_bytes = zip_path.read_bytes()
    archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
    to_sign_payload = {
        "schema": "soiadeck.plugin-to-sign/v1",
        "plugin_id": plugin_id,
        "version": version,
        "zip_filename": zip_path.name,
        "size_bytes": len(archive_bytes),
        "archive_sha256": archive_sha256,
        "manifest_digest": manifest_digest,
        "package_digest": package_digest,
        "signing_status": "unsigned",
    }
    to_sign_path.write_text(json.dumps(to_sign_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "plugin_id": plugin_id,
        "version": version,
        "zip_path": str(zip_path),
        "to_sign_path": str(to_sign_path),
        "archive_sha256": archive_sha256,
        "size_bytes": len(archive_bytes),
        "manifest_digest": manifest_digest,
        "package_digest": package_digest,
    }


def run_self_test() -> None:
    """Verify deterministic builds, checksums, and symlink rejection using synthetic fixtures."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        plugin_dir = root / "sample-plugin"
        (plugin_dir / "locales").mkdir(parents=True)
        manifest = {
            "schema": "soiadeck.plugin-manifest/v2",
            "plugin_id": "sample-plugin",
            "kind": "product",
            "version": "1.0.0",
            "api_version": "soiadeck.plugin/v2",
            "host_api": ">=0.0.1 <1.0.0",
            "display_name_key": "plugin.sample.name",
            "description_key": "plugin.sample.desc",
            "trust_tier": "verified-market",
            "runtime": "none",
            "dependencies": [],
            "optional_capabilities": [],
            "provides_capabilities": [],
            "required_platform_capabilities": [],
            "requires": [],
            "provides": [],
            "interfaces": [],
            "settings_schema": {"type": "object", "properties": {}, "additionalProperties": False},
            "entrypoints": {"web": ""},
            "children": [],
            "contributions": [
                {
                    "contribution_id": "sample.plugin.settings",
                    "contribution_type": "settings",
                    "resource_id": "sample.plugin.panel",
                }
            ],
            "storage": {
                "namespace": "sample-plugin",
                "migration_version": 1,
                "config_schema_version": 1,
                "blob_classes": [],
            },
            "locales": {
                "default_locale": "zh-CN",
                "supported_locales": ["zh-CN", "en-US"],
                "resources": {"zh-CN": "locales/zh-CN.json", "en-US": "locales/en-US.json"},
            },
            "lifecycle": {"state_model": "soiadeck.plugin-lifecycle/v1", "initial_state": "discovered"},
        }
        (plugin_dir / "soiadeck-plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        (plugin_dir / "locales" / "zh-CN.json").write_text('{"plugin.sample.name":"示例"}\n', encoding="utf-8")
        (plugin_dir / "locales" / "en-US.json").write_text('{"plugin.sample.name":"Sample"}\n', encoding="utf-8")

        out1 = root / "out1"
        out2 = root / "out2"
        res1 = build_plugin_package(plugin_dir, out1)
        res2 = build_plugin_package(plugin_dir, out2)
        if res1["archive_sha256"] != res2["archive_sha256"]:
            raise AssertionError("Deterministic build produced differing archive digests")

        with zipfile.ZipFile(Path(str(res1["zip_path"])), mode="r") as zf:
            names = set(zf.namelist())
            for expected in ("soiadeck-plugin.json", "checksums.txt", "signed-inventory.json"):
                if expected not in names:
                    raise AssertionError(f"Archive missing expected entry: {expected}")
            inventory = json.loads(zf.read("signed-inventory.json").decode("utf-8"))
            if inventory.get("signing_status") != "unsigned":
                raise AssertionError("Self-test package must remain unsigned")

        symlink_path = plugin_dir / "escape.txt"
        symlink_path.symlink_to(root / "nonexistent")
        try:
            build_plugin_package(plugin_dir, root / "out_bad")
        except ValueError:
            pass
        else:
            raise AssertionError("Expected symlink inside plugin source to be rejected")

    print("BUILD_PACKAGE_SELF_TEST: OK")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build deterministic unsigned SoiaDeck plugin packages.")
    parser.add_argument("--plugin", type=Path, help="Path to plugin source directory")
    parser.add_argument("--all", action="store_true", help="Build all plugins under plugins/")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "dist", help="Output directory")
    parser.add_argument("--self-test", action="store_true", help="Run packager self-tests and exit")
    args = parser.parse_args(argv)

    if args.self_test:
        run_self_test()
        return 0
    if not args.plugin and not args.all:
        parser.error("Provide --plugin <dir>, --all, or --self-test")

    targets: list[Path] = []
    if args.plugin:
        targets.append(args.plugin)
    if args.all:
        plugins_dir = REPO_ROOT / "plugins"
        if plugins_dir.is_dir():
            for child in sorted(plugins_dir.iterdir()):
                if child.is_dir() and (child / "soiadeck-plugin.json").is_file():
                    targets.append(child)

    results = [build_plugin_package(target, args.output_dir) for target in targets]
    print(json.dumps({"built": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
