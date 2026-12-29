"""Build-time vendoring and zero-drift verification for shared/ stdlib modules."""

from __future__ import annotations

from pathlib import Path

VENDOR_REL_DIR = "backend/_vendor"
VENDOR_INIT_CONTENT = '"""Vendored from repository shared/ modules; do not edit by hand."""\n'

SHARED_VENDOR_MAP: dict[str, tuple[str, ...]] = {
    "browser-host": (
        "plugin_protocol.py",
        "process_ledger_core.py",
        "takeover_state_core.py",
        "takeover_notifications_core.py",
        "mcp_token_uds_core.py",
    ),
    "ios-simulator": (
        "plugin_protocol.py",
        "process_ledger_core.py",
        "takeover_state_core.py",
        "takeover_notifications_core.py",
        "mcp_token_uds_core.py",
    ),
    "local-llm": (
        "plugin_protocol.py",
        "process_ledger_core.py",
    ),
    "local-network": (
        "plugin_protocol.py",
    ),
}


def expected_vendor_payloads(repo_root: Path, plugin_id: str) -> dict[str, bytes]:
    """Return canonical {relative_path: bytes} for all shared modules vendored into a plugin."""
    modules = SHARED_VENDOR_MAP.get(plugin_id)
    if not modules:
        return {}
    shared_dir = repo_root / "shared"
    payloads: dict[str, bytes] = {
        f"{VENDOR_REL_DIR}/__init__.py": VENDOR_INIT_CONTENT.encode("utf-8"),
    }
    for name in modules:
        src = shared_dir / name
        if not src.is_file():
            raise ValueError(f"Missing canonical shared module: shared/{name}")
        payloads[f"{VENDOR_REL_DIR}/{name}"] = src.read_bytes()
    return payloads


def sync_plugin_vendor(repo_root: Path, plugin_id: str) -> list[str]:
    """Synchronize vendored shared/ modules into plugins/<plugin_id>/backend/_vendor/."""
    payloads = expected_vendor_payloads(repo_root, plugin_id)
    if not payloads:
        return []
    plugin_dir = repo_root / "plugins" / plugin_id
    vendor_dir = plugin_dir / VENDOR_REL_DIR
    vendor_dir.mkdir(parents=True, exist_ok=True)
    expected_names = {Path(rel).name for rel in payloads}
    for existing in list(vendor_dir.iterdir()):
        if existing.is_file() and existing.name not in expected_names:
            existing.unlink()
    written: list[str] = []
    for rel, data in sorted(payloads.items()):
        dest = plugin_dir / rel
        if not dest.is_file() or dest.read_bytes() != data:
            dest.write_bytes(data)
            written.append(f"plugins/{plugin_id}/{rel}")
    return written


def sync_all_vendors(repo_root: Path) -> list[str]:
    """Synchronize every plugin declared in SHARED_VENDOR_MAP."""
    changed: list[str] = []
    for plugin_id in sorted(SHARED_VENDOR_MAP):
        if (repo_root / "plugins" / plugin_id).is_dir():
            changed.extend(sync_plugin_vendor(repo_root, plugin_id))
    return changed


def check_plugin_vendor(repo_root: Path, plugin_id: str, errors: list[str]) -> None:
    """Verify vendored copies match shared/ byte-for-byte with no stale extra files."""
    if plugin_id not in SHARED_VENDOR_MAP:
        return
    plugin_dir = repo_root / "plugins" / plugin_id
    if not plugin_dir.is_dir():
        return
    try:
        expected = expected_vendor_payloads(repo_root, plugin_id)
    except ValueError as exc:
        errors.append(str(exc))
        return
    vendor_dir = plugin_dir / VENDOR_REL_DIR
    if not vendor_dir.is_dir():
        errors.append(
            f"plugins/{plugin_id} missing {VENDOR_REL_DIR}/; run tools/build_package.py --sync-shared"
        )
        return
    expected_names = {Path(rel).name for rel in expected}
    for entry in sorted(vendor_dir.iterdir()):
        if entry.name == "__pycache__":
            continue
        if entry.is_symlink():
            errors.append(f"Symlink forbidden in plugins/{plugin_id}/{VENDOR_REL_DIR}/{entry.name}")
            continue
        if entry.is_dir() or entry.name not in expected_names:
            errors.append(
                f"Unexpected stale file in plugins/{plugin_id}/{VENDOR_REL_DIR}/{entry.name}; "
                "run tools/build_package.py --sync-shared"
            )
    for rel, data in sorted(expected.items()):
        dest = plugin_dir / rel
        if not dest.is_file():
            errors.append(
                f"Missing vendored file plugins/{plugin_id}/{rel}; run tools/build_package.py --sync-shared"
            )
            continue
        if dest.read_bytes() != data:
            errors.append(
                f"Vendored drift detected in plugins/{plugin_id}/{rel}; run tools/build_package.py --sync-shared"
            )


def check_all_vendors(repo_root: Path, errors: list[str]) -> None:
    """Verify zero drift across all plugins listed in SHARED_VENDOR_MAP."""
    for plugin_id in sorted(SHARED_VENDOR_MAP):
        check_plugin_vendor(repo_root, plugin_id, errors)
