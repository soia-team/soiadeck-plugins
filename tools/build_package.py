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

from published_versions import check_publishable, published_versions
from shared_vendor import SHARED_VENDOR_MAP, check_all_vendors, expected_vendor_payloads, sync_all_vendors
from web_bundle import BUILD_INFO, LOCK_NAME, LOCK_SCHEMA, WEB_DIST_FILES, WEB_ENTRY
from web_bundle import check_build, dist_digests, source_digest

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
EXCLUDED_TOP_DIRS = {"tests", "__pycache__", ".pytest_cache"}
# Of web/, only the built UI ships; its sources and lock file stay in the repository.
WEB_PACKAGE_PATHS = {f"web/dist/{name}" for name in (*WEB_DIST_FILES, BUILD_INFO)}
SKIPPED_DIRS = {"__pycache__", ".pytest_cache", "node_modules"}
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


def _declares_web(plugin_dir: Path) -> bool:
    manifest_path = plugin_dir / "soiadeck-plugin.json"
    if not manifest_path.is_file():
        return False
    entrypoints = json.loads(manifest_path.read_text(encoding="utf-8")).get("entrypoints")
    entry = entrypoints.get("web") if isinstance(entrypoints, dict) else None
    if not entry:
        return False
    if entry != WEB_ENTRY:
        raise ValueError(f"entrypoints.web must be {WEB_ENTRY}")
    return True


def _collect_plugin_files(plugin_dir: Path, *, include_web: bool = True) -> dict[str, bytes]:
    if not plugin_dir.is_dir():
        raise ValueError(f"Plugin directory does not exist: {plugin_dir}")
    declares_web = _declares_web(plugin_dir) and include_web
    if declares_web:
        check_build(plugin_dir)
    resolved_root = plugin_dir.resolve()
    files: dict[str, bytes] = {}
    for root, dirs, names in os.walk(plugin_dir, followlinks=False):
        root_path = Path(root)
        dirs[:] = sorted(d for d in dirs if d not in SKIPPED_DIRS)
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
            if rel.parts[0] == "web" and not (declares_web and rel_posix in WEB_PACKAGE_PATHS):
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


def build_plugin_package(
    plugin_dir: Path,
    output_dir: Path,
    *,
    repo_root: Path | None = None,
) -> dict[str, object]:
    """Build deterministic unsigned zip, checksums.txt, signed-inventory.json, and .to-sign.json."""
    content_files = _collect_plugin_files(plugin_dir)
    manifest = json.loads(content_files["soiadeck-plugin.json"].decode("utf-8"))
    plugin_id = str(manifest.get("plugin_id", "")).strip()
    version = str(manifest.get("version", "")).strip()
    if not plugin_id or not version:
        raise ValueError("Manifest must declare non-empty plugin_id and version")
    if plugin_dir.name != plugin_id:
        raise ValueError(f"Directory name '{plugin_dir.name}' must match plugin_id '{plugin_id}'")
    vendor_root = REPO_ROOT if repo_root is None else repo_root
    if plugin_id in SHARED_VENDOR_MAP and (vendor_root / "shared").is_dir():
        vendor_files = expected_vendor_payloads(vendor_root, plugin_id)
        for rel_path, payload in vendor_files.items():
            content_files[rel_path] = payload
        content_files = dict(sorted(content_files.items()))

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

        symlink_path.unlink()
        dist = plugin_dir / "web" / "dist"
        (plugin_dir / "web" / "src").mkdir(parents=True)
        dist.mkdir()
        (plugin_dir / "web" / "src" / "index.ts").write_text("export {};\n", encoding="utf-8")
        lock = {"schema": LOCK_SCHEMA, "host_commit": "0" * 40}
        (plugin_dir / "web" / LOCK_NAME).write_text(json.dumps(lock), encoding="utf-8")
        for name in WEB_DIST_FILES:
            (dist / name).write_text("built\n", encoding="utf-8")
        info = {"source_digest": source_digest(plugin_dir), "files": dist_digests(plugin_dir)}
        (dist / BUILD_INFO).write_text(json.dumps(info), encoding="utf-8")
        manifest["entrypoints"] = {"web": WEB_ENTRY}
        (plugin_dir / "soiadeck-plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
        with zipfile.ZipFile(Path(str(build_plugin_package(plugin_dir, root / "web")["zip_path"]))) as zf:
            shipped = {name for name in zf.namelist() if name.startswith("web/")}
        if shipped != WEB_PACKAGE_PATHS:
            raise AssertionError(f"Expected only the built UI from web/, got: {sorted(shipped)}")
        for stale in (plugin_dir / "web" / "src" / "index.ts", dist / "index.js"):
            original = stale.read_text(encoding="utf-8")
            stale.write_text(original + "// changed\n", encoding="utf-8")
            try:
                build_plugin_package(plugin_dir, root / "stale")
            except ValueError:
                stale.write_text(original, encoding="utf-8")
            else:
                raise AssertionError(f"Expected a stale build to be rejected after changing {stale.name}")

        # Verify build-time vendoring injects canonical shared/ modules into zip archives.
        vendor_root = root / "vendor-repo"
        (vendor_root / "shared").mkdir(parents=True)
        (vendor_root / "shared" / "plugin_protocol.py").write_text("PLUGIN_ENV_PREFIX = 'SOIADECK_PLUGIN_'\n", encoding="utf-8")
        vplugin = vendor_root / "plugins" / "local-network"
        (vplugin / "locales").mkdir(parents=True)
        vmanifest = dict(manifest, plugin_id="local-network", entrypoints={"web": ""})
        (vplugin / "soiadeck-plugin.json").write_text(json.dumps(vmanifest), encoding="utf-8")
        (vplugin / "locales" / "zh-CN.json").write_text('{"a":"b"}\n', encoding="utf-8")
        (vplugin / "locales" / "en-US.json").write_text('{"a":"b"}\n', encoding="utf-8")
        built_vendor = build_plugin_package(vplugin, root / "vendor-out", repo_root=vendor_root)
        with zipfile.ZipFile(Path(str(built_vendor["zip_path"]))) as zf:
            if "backend/_vendor/plugin_protocol.py" not in zf.namelist():
                raise AssertionError("Expected build-time vendored plugin_protocol.py inside package")
            if zf.read("backend/_vendor/plugin_protocol.py") != (vendor_root / "shared" / "plugin_protocol.py").read_bytes():
                raise AssertionError("Expected vendored payload inside package to match shared/ byte-for-byte")
        sync_all_vendors(vendor_root)
        drift_errors: list[str] = []
        check_all_vendors(vendor_root, drift_errors)
        if drift_errors:
            raise AssertionError(f"Expected freshly synced vendor to pass check, got: {drift_errors}")
        (vplugin / "backend" / "_vendor" / "plugin_protocol.py").write_text("# tampered\n", encoding="utf-8")
        drift_errors = []
        check_all_vendors(vendor_root, drift_errors)
        if not any("drift" in msg.lower() for msg in drift_errors):
            raise AssertionError(f"Expected tampered vendor copy to fail check, got: {drift_errors}")

    print("BUILD_PACKAGE_SELF_TEST: OK")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build deterministic unsigned SoiaDeck plugin packages.")
    parser.add_argument("--plugin", type=Path, help="Path to plugin source directory")
    parser.add_argument("--all", action="store_true", help="Build all plugins under plugins/")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "dist", help="Output directory")
    parser.add_argument("--sync-shared", action="store_true", help="Synchronize shared/ modules into plugin backend/_vendor/")
    parser.add_argument("--check-shared", action="store_true", help="Verify plugin backend/_vendor/ matches shared/ byte-for-byte")
    parser.add_argument("--self-test", action="store_true", help="Run packager self-tests and exit")
    args = parser.parse_args(argv)

    if args.self_test:
        run_self_test()
        return 0
    if args.sync_shared:
        changed = sync_all_vendors(REPO_ROOT)
        print(json.dumps({"synced": changed}, ensure_ascii=False, indent=2))
        return 0
    if args.check_shared:
        errors: list[str] = []
        check_all_vendors(REPO_ROOT, errors)
        if errors:
            for err in errors:
                print(f"ERROR: {err}", file=sys.stderr)
            return 1
        print("SHARED_VENDOR_CHECK: OK")
        return 0
    if not args.plugin and not args.all:
        parser.error("Provide --plugin <dir>, --all, --sync-shared, --check-shared, or --self-test")

    targets: list[Path] = []
    if args.plugin:
        targets.append(args.plugin)
    if args.all:
        plugins_dir = REPO_ROOT / "plugins"
        if plugins_dir.is_dir():
            for child in sorted(plugins_dir.iterdir()):
                if child.is_dir() and (child / "soiadeck-plugin.json").is_file():
                    targets.append(child)

    published = published_versions(REPO_ROOT)
    results = []
    for target in targets:
        result = build_plugin_package(target, args.output_dir)
        try:
            # Archive bytes depend on the local zlib, so a rebuild is compared by content.
            content = {"package_digest": result["package_digest"]}
            check_publishable(
                published, str(result["plugin_id"]), str(result["version"]), content, required=("package_digest",)
            )
        except ValueError as exc:
            Path(str(result["zip_path"])).unlink()
            Path(str(result["to_sign_path"])).unlink()
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        results.append(result)
    print(json.dumps({"built": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
