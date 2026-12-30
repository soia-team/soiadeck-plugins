#!/usr/bin/env python3
"""Repository verification gates for soia-team/soiadeck-plugins."""

from __future__ import annotations

import argparse
import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from build_package import _collect_plugin_files, _declares_web, canonical_manifest_digest, compute_package_digest
from shared_vendor import check_all_vendors
from sign_release import parse_signature_file, verify_detached_signature
from web_bundle import BUILD_INFO, LOCK_NAME, LOCK_SCHEMA, RELEASED_BUILD_INFO, WEB_DIST_FILES, WEB_ENTRY
from web_bundle import read_lock, released_dist_digests, source_digest

REPO_ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "dist", "build", "node_modules", ".claim-brief"}
FORBIDDEN_BINARY_SUFFIXES = (".zip", ".key", ".pem", ".priv", ".p8")
PRIVATE_KEY_MARKERS = (
    "-----BEGIN " + "PRIVATE KEY-----",
    "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
    "-----BEGIN " + "EC PRIVATE KEY-----",
    "-----BEGIN " + "RSA PRIVATE KEY-----",
    '"private_' + 'key_b64"',
    '"secret_' + 'key_b64"',
)
LOCAL_PATH_PATTERNS = (
    re.compile(r"/Us" + r"ers/[A-Za-z0-9._-]+"),
    re.compile(r"C:\\Us" + r"ers\\[A-Za-z0-9._-]+"),
)
SVG_UNSAFE_PATTERNS = (
    re.compile(r"<script[\s>]", re.IGNORECASE),
    re.compile(r"<foreignObject[\s>]", re.IGNORECASE),
    re.compile(r"javascript:", re.IGNORECASE),
    re.compile(r"\bon[a-z]+\s*=", re.IGNORECASE),
    re.compile(r"(?:href|src)\s*=\s*[\"'](?!#|data:image/)", re.IGNORECASE),
    re.compile(r"url\(\s*[\"']?(?!#|data:image/)", re.IGNORECASE),
    re.compile(r"@import", re.IGNORECASE),
)
REQUIRED_MANIFEST_FIELDS = {
    "schema",
    "plugin_id",
    "kind",
    "version",
    "api_version",
    "host_api",
    "display_name_key",
    "description_key",
    "trust_tier",
    "runtime",
    "dependencies",
    "optional_capabilities",
    "provides_capabilities",
    "required_platform_capabilities",
    "requires",
    "provides",
    "interfaces",
    "settings_schema",
    "entrypoints",
    "children",
    "contributions",
    "storage",
    "locales",
    "lifecycle",
}
STDLIB_MODULES = frozenset(getattr(sys, "stdlib_module_names", set()))
CAPABILITY_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)*:[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)*$")
STABLE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)+$")
FOUR_SEGMENT_PLUGIN_ID_PATTERN = re.compile(
    r"^[a-z][a-z0-9]*-[a-z][a-z0-9]*-[a-z][a-z0-9]*-[a-z][a-z0-9]*$"
)
# Only pre-existing high-coupling runtime plugins may keep non-4-segment IDs.
LEGACY_PLUGIN_ID_ALLOWLIST = frozenset({
    "browser-host",
    "ios-simulator",
    "local-llm",
    "local-network",
})
ALLOWED_PLUGIN_CATEGORIES = frozenset({"agents", "tools", "notify", "themes", "other"})
REQUIRED_LOCALE_KEYS = ("zh-CN", "en-US")
MAX_DISPLAY_NAME_LEN = 120
MAX_SUMMARY_LEN = 240
# The first interface version that loads a plugin's own UI. An older platform installs such
# a package without complaint and then cannot open its pages.
WEB_MIN_HOST_API = (0, 20, 0)
LOWER_BOUND_PATTERN = re.compile(r">=\s*(\d+)\.(\d+)\.(\d+)")
ALLOWED_MANIFEST_PLATFORMS = frozenset({"darwin", "win32", "linux"})
ALLOWED_MANIFEST_ARCH = frozenset({"arm64", "x64"})
WEB_HOST_PACKAGE_ALLOWLIST = frozenset({
    "@soiadeck/client-sdk-ts",
    "@soiadeck/i18n-ts",
    "@soiadeck/plugin-api-ts",
    "@soiadeck/ui-system-ts",
})
# Frozen legacy debt only for pre-existing migrated built-in plugins.
LEGACY_WEB_HOST_PACKAGE_ALLOWLIST: dict[str, frozenset[str]] = {
    "local-llm": frozenset({
        "@soiadeck/cache-core-ts",
        "@soiadeck/error-view-ts",
        "@soiadeck/redaction-ts",
    }),
    "local-network": frozenset({
        "@soiadeck/cache-core-ts",
        "@soiadeck/error-view-ts",
    }),
}
WEB_SOURCE_SUFFIXES = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".mts", ".cjs", ".cts"})
WEB_IMPORT_PATTERN = re.compile(
    r"""(?:(?:import|export)\s+(?:type\s+)?(?:[\s\S]*?\s+from\s+)?|import\s*\(\s*|require\s*\(\s*)["'](@soiadeck/[^"']+)["']"""
)


REVOCATIONS_MIN_REMAINING_DAYS = 30


def _check_revocations_expiry(
    rev_doc: dict[str, object],
    errors: list[str],
    *,
    now: datetime | None = None,
    min_remaining_days: int = REVOCATIONS_MIN_REMAINING_DAYS,
) -> None:
    raw = rev_doc.get("expires_at")
    if not isinstance(raw, str) or not raw.strip():
        errors.append("revocations.json missing non-empty expires_at timestamp")
        return
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        errors.append(f"revocations.json invalid expires_at timestamp {raw!r}: {exc}")
        return
    if parsed.tzinfo is None:
        errors.append(f"revocations.json expires_at must include timezone offset or Z: {raw!r}")
        return
    current = now if now is not None else datetime.now(timezone.utc)
    if parsed <= current:
        errors.append(f"revocations.json expired at {raw} (now={current.strftime('%Y-%m-%dT%H:%M:%SZ')})")
    elif parsed <= current + timedelta(days=min_remaining_days):
        errors.append(
            f"revocations.json expires within {min_remaining_days} days ({raw}); renew and re-sign revocations.json"
        )


def _check_market_signatures(repo_root: Path, *, verify_crypto: bool, errors: list[str]) -> None:
    publishers_path = repo_root / "keys" / "official-publishers.json"
    known_key_ids: set[str] = set()
    if publishers_path.is_file():
        pubs_doc = json.loads(publishers_path.read_text(encoding="utf-8"))
        known_key_ids = {
            str(entry["key_id"])
            for entry in pubs_doc.get("publishers", [])
            if isinstance(entry, dict) and entry.get("key_id")
        }
    for name in ("registry.json", "revocations.json"):
        doc_path = repo_root / name
        sig_path = repo_root / f"{name}.sig"
        if not sig_path.is_file():
            errors.append(f"Missing required signature file: {name}.sig")
            continue
        try:
            embedded_key_id, _ = parse_signature_file(sig_path)
        except ValueError as exc:
            errors.append(f"Invalid signature file {name}.sig: {exc}")
            continue
        if embedded_key_id is not None and known_key_ids and embedded_key_id not in known_key_ids:
            errors.append(f"{name}.sig references unknown key_id '{embedded_key_id}'")
        if verify_crypto and doc_path.is_file() and publishers_path.is_file():
            try:
                verify_detached_signature(doc_path, sig_path, publishers_path=publishers_path)
            except Exception as exc:
                errors.append(f"Cryptographic signature verification failed for {name}.sig: {exc}")


def _iter_repo_files(repo_root: Path) -> list[Path]:
    files: list[Path] = []
    for root, dirs, names in os.walk(repo_root, followlinks=False):
        root_path = Path(root)
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            if name in {".git", ".DS_Store"}:
                continue
            files.append(root_path / name)
    return files


def _check_schemas(repo_root: Path, errors: list[str]) -> None:
    expected_schemas = (
        "plugin-manifest-v2.schema.json",
        "capability-descriptor.schema.json",
        "official-publishers.schema.json",
        "registry.schema.json",
        "revocations.schema.json",
    )
    schemas_dir = repo_root / "schemas"
    for filename in expected_schemas:
        schema_path = schemas_dir / filename
        if not schema_path.is_file():
            errors.append(f"Missing required schema file: schemas/{filename}")
            continue
        try:
            data = json.loads(schema_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"Invalid JSON in schemas/{filename}: {exc}")
            continue
        if not isinstance(data, dict) or "$schema" not in data or "$id" not in data:
            errors.append(f"Schema missing $schema or $id: schemas/{filename}")


def _check_root_json_docs(repo_root: Path, strict_release: bool, errors: list[str]) -> None:
    publishers_path = repo_root / "keys" / "official-publishers.json"
    registry_path = repo_root / "registry.json"
    revocations_path = repo_root / "revocations.json"

    for rel, path in (
        ("keys/official-publishers.json", publishers_path),
        ("registry.json", registry_path),
        ("revocations.json", revocations_path),
    ):
        if not path.is_file():
            errors.append(f"Missing required file: {rel}")

    if publishers_path.is_file():
        pubs_doc = json.loads(publishers_path.read_text(encoding="utf-8"))
        if pubs_doc.get("schema") != "soiadeck.official-publishers/v1":
            errors.append("keys/official-publishers.json schema mismatch")
        publishers = pubs_doc.get("publishers")
        if not isinstance(publishers, list) or not publishers:
            errors.append("keys/official-publishers.json must contain at least one publisher entry")
        else:
            for idx, entry in enumerate(publishers):
                if not isinstance(entry, dict):
                    errors.append(f"publishers[{idx}] must be an object")
                    continue
                if entry.get("algorithm") != "ed25519":
                    errors.append(f"publishers[{idx}].algorithm must be ed25519")
                fpr = entry.get("fingerprint", "")
                if not isinstance(fpr, str) or len(fpr) != 26:
                    errors.append(f"publishers[{idx}].fingerprint must be 26 characters")
                status = entry.get("status")
                if status not in {"placeholder", "active", "rotated", "revoked"}:
                    errors.append(f"publishers[{idx}].status is invalid: {status}")
                if strict_release and status == "placeholder":
                    errors.append(f"publishers[{idx}] is still a placeholder under --strict-release")

    if registry_path.is_file():
        reg_doc = json.loads(registry_path.read_text(encoding="utf-8"))
        if reg_doc.get("schema") != "soiadeck.plugin-registry/v1":
            errors.append("registry.json schema mismatch")
        if reg_doc.get("publisher_keys_ref") != "keys/official-publishers.json":
            errors.append("registry.json publisher_keys_ref mismatch")

    if revocations_path.is_file():
        rev_doc = json.loads(revocations_path.read_text(encoding="utf-8"))
        if rev_doc.get("schema") != "soiadeck.plugin-revocations/v1":
            errors.append("revocations.json schema mismatch")
        if not isinstance(rev_doc.get("revocations"), list):
            errors.append("revocations.json revocations must be an array")
        _check_revocations_expiry(rev_doc, errors)


def _validate_manifest_jsonschema(repo_root: Path, jsonschema_mod: object, errors: list[str]) -> None:
    schemas_dir = repo_root / "schemas"
    manifest_schema_path = schemas_dir / "plugin-manifest-v2.schema.json"
    cap_schema_path = schemas_dir / "capability-descriptor.schema.json"
    if not manifest_schema_path.is_file() or not cap_schema_path.is_file():
        return
    manifest_schema = json.loads(manifest_schema_path.read_text(encoding="utf-8"))
    cap_schema = json.loads(cap_schema_path.read_text(encoding="utf-8"))
    try:
        from referencing import Registry, Resource  # type: ignore

        reg = Registry().with_resources(
            [
                (manifest_schema["$id"], Resource.from_contents(manifest_schema)),
                (cap_schema["$id"], Resource.from_contents(cap_schema)),
            ]
        )
        validator = jsonschema_mod.Draft202012Validator(manifest_schema, registry=reg)  # type: ignore[attr-defined]
    except ImportError:
        store = {cap_schema["$id"]: cap_schema}
        resolver = jsonschema_mod.RefResolver.from_schema(manifest_schema, store=store)  # type: ignore[attr-defined]
        validator = jsonschema_mod.Draft202012Validator(manifest_schema, resolver=resolver)  # type: ignore[attr-defined]

    plugins_dir = repo_root / "plugins"
    if not plugins_dir.is_dir():
        return
    for plugin_dir in sorted(plugins_dir.iterdir()):
        manifest_path = plugin_dir / "soiadeck-plugin.json"
        if not plugin_dir.is_dir() or not manifest_path.is_file():
            continue
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        for exc in validator.iter_errors(data):
            errors.append(f"Schema validation failed for plugins/{plugin_dir.name}/soiadeck-plugin.json: {exc.message}")


def _check_jsonschema_if_available(repo_root: Path, errors: list[str]) -> None:
    try:
        import jsonschema  # type: ignore
    except ImportError:
        return
    pairs = (
        ("keys/official-publishers.json", "schemas/official-publishers.schema.json"),
        ("registry.json", "schemas/registry.schema.json"),
        ("revocations.json", "schemas/revocations.schema.json"),
    )
    for data_rel, schema_rel in pairs:
        data_path = repo_root / data_rel
        schema_path = repo_root / schema_rel
        if not data_path.is_file() or not schema_path.is_file():
            continue
        data = json.loads(data_path.read_text(encoding="utf-8"))
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        try:
            jsonschema.Draft202012Validator(schema).validate(data)
        except jsonschema.ValidationError as exc:
            errors.append(f"Schema validation failed for {data_rel}: {exc.message}")
    _validate_manifest_jsonschema(repo_root, jsonschema, errors)


def _check_backend_ast(
    py_file: Path,
    rel_str: str,
    errors: list[str],
    *,
    check_imports: bool = True,
) -> None:
    try:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel_str)
    except (OSError, UnicodeDecodeError, SyntaxError) as exc:
        errors.append(f"Failed to parse Python file {rel_str}: {exc}")
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_mod = alias.name.split(".", 1)[0]
                if top_mod == "nacl" or (
                    check_imports
                    and top_mod not in STDLIB_MODULES
                    and not (py_file.parent / f"{top_mod}.py").is_file()
                ):
                    errors.append(f"Forbidden non-stdlib import '{alias.name}' in {rel_str}:{node.lineno}")
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            top_mod = node.module.split(".", 1)[0]
            if top_mod == "nacl" or (
                check_imports
                and top_mod not in STDLIB_MODULES
                and not (py_file.parent / f"{top_mod}.py").is_file()
            ):
                errors.append(f"Forbidden non-stdlib import '{node.module}' in {rel_str}:{node.lineno}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
                errors.append(f"Forbidden builtin call '{node.func.id}' in {rel_str}:{node.lineno}")
            elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                if node.func.value.id == "os" and node.func.attr == "system":
                    errors.append(f"Forbidden os.system call in {rel_str}:{node.lineno}")
                if node.func.value.id == "subprocess":
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            errors.append(f"Forbidden subprocess shell=True in {rel_str}:{node.lineno}")


def _check_plugin_python_files(repo_root: Path, plugins_dir: Path, errors: list[str]) -> None:
    for py_file in sorted(plugins_dir.rglob("*.py")):
        rel = py_file.relative_to(plugins_dir)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        is_plugin_test = len(rel.parts) >= 3 and rel.parts[1] == "tests"
        _check_backend_ast(
            py_file,
            py_file.relative_to(repo_root).as_posix(),
            errors,
            check_imports=not is_plugin_test,
        )


def _check_plugin_id_naming(label: str, plugin_id: object, errors: list[str]) -> None:
    if not isinstance(plugin_id, str) or not plugin_id:
        errors.append(f"{label} plugin_id must be a non-empty string")
        return
    if FOUR_SEGMENT_PLUGIN_ID_PATTERN.fullmatch(plugin_id) or plugin_id in LEGACY_PLUGIN_ID_ALLOWLIST:
        return
    errors.append(
        f"{label} plugin_id {plugin_id!r} must follow 4-segment kebab-case "
        "(<domain>-<category/protocol>-<object>-<form>) or be in LEGACY_PLUGIN_ID_ALLOWLIST"
    )


def _check_localized_text_map(
    label: str,
    field: str,
    value: object,
    max_len: int,
    errors: list[str],
) -> None:
    if not isinstance(value, dict):
        errors.append(f"{label} {field} must be an object with required keys zh-CN and en-US")
        return
    for locale in REQUIRED_LOCALE_KEYS:
        if locale not in value:
            errors.append(f"{label} {field} missing required locale {locale!r}")
    for locale, text in value.items():
        if not isinstance(locale, str) or not locale or locale != locale.strip():
            errors.append(f"{label} {field} contains an invalid locale key: {locale!r}")
            continue
        if not isinstance(text, str) or not text.strip():
            errors.append(f"{label} {field}[{locale!r}] must be a non-empty string")
        elif len(text) > max_len:
            errors.append(f"{label} {field}[{locale!r}] exceeds max length {max_len} (got {len(text)})")


def _check_market_metadata(label: str, manifest: dict, errors: list[str]) -> None:
    category = manifest.get("category")
    if not isinstance(category, str) or category not in ALLOWED_PLUGIN_CATEGORIES:
        allowed = ", ".join(sorted(ALLOWED_PLUGIN_CATEGORIES))
        errors.append(f"{label} category must be one of [{allowed}], got {category!r}")
    _check_localized_text_map(label, "display_name", manifest.get("display_name"), MAX_DISPLAY_NAME_LEN, errors)
    _check_localized_text_map(label, "summary", manifest.get("summary"), MAX_SUMMARY_LEN, errors)


def _check_shared_modules(repo_root: Path, errors: list[str]) -> None:
    shared_dir = repo_root / "shared"
    if not shared_dir.is_dir():
        return
    for py_file in sorted(shared_dir.rglob("*.py")):
        rel = py_file.relative_to(shared_dir)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if py_file.is_symlink():
            errors.append(f"Symlink forbidden in shared/: {rel.as_posix()}")
            continue
        _check_backend_ast(
            py_file,
            py_file.relative_to(repo_root).as_posix(),
            errors,
            check_imports=True,
        )


def _check_platform_constraints(label: str, manifest: dict, errors: list[str]) -> None:
    for field, allowed in (
        ("platforms", ALLOWED_MANIFEST_PLATFORMS),
        ("arch", ALLOWED_MANIFEST_ARCH),
    ):
        if field not in manifest:
            continue
        value = manifest.get(field)
        if not isinstance(value, list) or not value:
            errors.append(f"{label} {field} must be a non-empty array when declared")
            continue
        seen: set[str] = set()
        for item in value:
            if not isinstance(item, str) or item not in allowed:
                allowed_str = ", ".join(sorted(allowed))
                errors.append(f"{label} {field} contains unsupported value {item!r}; allowed: [{allowed_str}]")
                continue
            if item in seen:
                errors.append(f"{label} {field} contains duplicate value {item!r}")
            seen.add(item)


def _normalize_host_package(specifier: str) -> str:
    parts = specifier.split("/")
    return "/".join(parts[:2]) if len(parts) >= 2 else specifier


def _check_web_host_packages(plugin_dir: Path, errors: list[str]) -> None:
    label = f"plugins/{plugin_dir.name}"
    allowed = WEB_HOST_PACKAGE_ALLOWLIST | LEGACY_WEB_HOST_PACKAGE_ALLOWLIST.get(plugin_dir.name, frozenset())
    pkg_json = plugin_dir / "web" / "package.json"
    if pkg_json.is_file():
        try:
            doc = json.loads(pkg_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{label} invalid web/package.json: {exc}")
        else:
            if isinstance(doc, dict):
                for section in ("dependencies", "peerDependencies", "optionalDependencies", "devDependencies"):
                    deps = doc.get(section)
                    if not isinstance(deps, dict):
                        continue
                    for dep_name in sorted(deps):
                        if isinstance(dep_name, str) and dep_name.startswith("@soiadeck/"):
                            pkg = _normalize_host_package(dep_name)
                            if pkg not in allowed:
                                errors.append(
                                    f"{label} web/package.json {section} uses disallowed host package '{dep_name}'"
                                )
    src_dir = plugin_dir / "web" / "src"
    if not src_dir.is_dir():
        return
    for src_file in sorted(src_dir.rglob("*")):
        if not src_file.is_file() or src_file.suffix.lower() not in WEB_SOURCE_SUFFIXES:
            continue
        if any(part in SKIP_DIRS for part in src_file.relative_to(src_dir).parts):
            continue
        try:
            text = src_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        rel = src_file.relative_to(plugin_dir).as_posix()
        for match in WEB_IMPORT_PATTERN.finditer(text):
            spec = match.group(1)
            pkg = _normalize_host_package(spec)
            if pkg not in allowed:
                errors.append(f"{label} {rel} imports disallowed host package '{spec}'")


def _check_web_host_api(label: str, host_api: object, errors: list[str]) -> None:
    bounds = LOWER_BOUND_PATTERN.findall(host_api) if isinstance(host_api, str) else []
    if not any(tuple(map(int, bound)) >= WEB_MIN_HOST_API for bound in bounds):
        minimum = ".".join(map(str, WEB_MIN_HOST_API))
        errors.append(f"{label} declares a UI, so host_api must require >={minimum}, got {host_api!r}")


def _check_web(repo_root: Path, plugin_dir: Path, manifest: dict, errors: list[str]) -> None:
    label = f"plugins/{plugin_dir.name}"
    tracked = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "--", f"{label}/web/dist", f"{label}/web/src/i18n/generated"],
        capture_output=True,
        text=True,
    )
    if tracked.stdout.strip():
        errors.append(f"{label} build output must not be committed")
    entrypoints = manifest.get("entrypoints")
    entry = entrypoints.get("web") if isinstance(entrypoints, dict) else None
    if not entry:
        return
    if entry != WEB_ENTRY:
        errors.append(f"{label} entrypoints.web must be {WEB_ENTRY}")
    protocol = manifest.get("web_protocol")
    if not isinstance(protocol, int) or isinstance(protocol, bool) or protocol < 1:
        errors.append(f"{label} must declare web_protocol as a positive integer")
    _check_web_host_api(label, manifest.get("host_api"), errors)
    if not (plugin_dir / "web" / "src" / "index.ts").is_file():
        errors.append(f"{label} declares a UI but has no web/src/index.ts")
    try:
        read_lock(plugin_dir)
    except (ValueError, AttributeError) as exc:
        errors.append(f"{label} {exc}")
    _check_web_host_packages(plugin_dir, errors)


def _check_plugins(repo_root: Path, errors: list[str]) -> int:
    plugins_dir = repo_root / "plugins"
    if not plugins_dir.is_dir():
        return 0
    plugin_count = 0
    for plugin_dir in sorted(plugins_dir.iterdir()):
        if not plugin_dir.is_dir():
            continue
        plugin_count += 1
        manifest_path = plugin_dir / "soiadeck-plugin.json"
        if not manifest_path.is_file():
            errors.append(f"Plugin directory missing soiadeck-plugin.json: plugins/{plugin_dir.name}")
            continue
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        missing = sorted(REQUIRED_MANIFEST_FIELDS - set(manifest))
        if missing:
            errors.append(f"plugins/{plugin_dir.name} missing manifest fields: {', '.join(missing)}")
        if manifest.get("schema") != "soiadeck.plugin-manifest/v2":
            errors.append(f"plugins/{plugin_dir.name} must use soiadeck.plugin-manifest/v2")
        if manifest.get("plugin_id") != plugin_dir.name:
            errors.append(f"plugins/{plugin_dir.name} plugin_id mismatch")
        _check_plugin_id_naming(f"plugins/{plugin_dir.name}", manifest.get("plugin_id"), errors)
        _check_market_metadata(f"plugins/{plugin_dir.name}", manifest, errors)
        _check_platform_constraints(f"plugins/{plugin_dir.name}", manifest, errors)
        if manifest.get("runtime") not in {"subprocess", "none"}:
            errors.append(f"plugins/{plugin_dir.name} runtime must be subprocess or none")
        mem_limit = manifest.get("memory_limit_mb")
        if mem_limit is not None and (not isinstance(mem_limit, int) or not 1 <= mem_limit <= 512):
            errors.append(f"plugins/{plugin_dir.name} memory_limit_mb must be integer in [1, 512]")
        storage = manifest.get("storage")
        if isinstance(storage, dict) and storage.get("databases"):
            errors.append(f"plugins/{plugin_dir.name} third-party custom databases are forbidden")
        for field in ("provides_capabilities", "provides", "optional_capabilities", "required_platform_capabilities"):
            for idx, item in enumerate(manifest.get(field, [])):
                cap_id = item.get("capability_id", "") if isinstance(item, dict) else ""
                if not isinstance(cap_id, str) or not CAPABILITY_ID_PATTERN.match(cap_id):
                    errors.append(f"plugins/{plugin_dir.name} {field}[{idx}].capability_id invalid: {cap_id!r}")
        for idx, req in enumerate(manifest.get("requires", [])):
            if not isinstance(req, dict) or not isinstance(req.get("version_range"), str) or "contract_version" in req:
                errors.append(f"plugins/{plugin_dir.name} requires[{idx}] must declare version_range without contract_version")
        for idx, contrib in enumerate(manifest.get("contributions", [])):
            if isinstance(contrib, dict) and "resource_id" in contrib:
                cid = contrib.get("contribution_id", "")
                rid = contrib.get("resource_id", "")
                if not isinstance(cid, str) or not STABLE_ID_PATTERN.match(cid):
                    errors.append(f"plugins/{plugin_dir.name} contributions[{idx}].contribution_id invalid: {cid!r}")
                if not isinstance(rid, str) or not STABLE_ID_PATTERN.match(rid):
                    errors.append(f"plugins/{plugin_dir.name} contributions[{idx}].resource_id invalid: {rid!r}")
        for idx, iface in enumerate(manifest.get("interfaces", [])):
            if isinstance(iface, dict):
                if iface.get("remote_access") is True or iface.get("ingress", "local") != "local":
                    errors.append(f"plugins/{plugin_dir.name} interface[{idx}] violates local-only ingress")
                op_class = iface.get("operation_class")
                if op_class in {"command", "host_action"}:
                    eff_idem = iface.get("idempotency") or "key_required"
                    stable_errs = set(iface.get("stable_errors") or [])
                    if eff_idem in {"key_required", "optional_client_request_id"} and "conflict.idempotency" not in stable_errs:
                        errors.append(
                            f"plugins/{plugin_dir.name} interface[{idx}] omits conflict.idempotency for idempotency={eff_idem!r}"
                        )
        _check_web(repo_root, plugin_dir, manifest, errors)
        assets_dir = plugin_dir / "assets"
        if assets_dir.is_dir():
            for svg_file in sorted(assets_dir.rglob("*.svg")):
                svg_text = svg_file.read_text(encoding="utf-8", errors="ignore")
                for pattern in SVG_UNSAFE_PATTERNS:
                    if pattern.search(svg_text):
                        errors.append(f"Unsafe SVG content in {svg_file.relative_to(repo_root).as_posix()}")
        themes_dir = plugin_dir / "themes"
        if themes_dir.is_dir():
            for theme_dir in sorted(themes_dir.iterdir()):
                if not theme_dir.is_dir():
                    continue
                theme_manifest = theme_dir / "soiadeck-theme.json"
                if not theme_manifest.is_file():
                    errors.append(f"Missing soiadeck-theme.json in {theme_dir.relative_to(repo_root).as_posix()}")
                else:
                    try:
                        theme_doc = json.loads(theme_manifest.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError) as exc:
                        errors.append(f"Invalid JSON in {theme_manifest.relative_to(repo_root).as_posix()}: {exc}")
                    else:
                        if theme_doc.get("schema") != "soiadeck.theme-pack/v1":
                            errors.append(f"Theme schema mismatch in {theme_manifest.relative_to(repo_root).as_posix()}")
                        if theme_doc.get("theme_id") != theme_dir.name:
                            errors.append(f"Theme theme_id mismatch in {theme_manifest.relative_to(repo_root).as_posix()}")
                for svg_file in sorted(theme_dir.rglob("*.svg")):
                    svg_text = svg_file.read_text(encoding="utf-8", errors="ignore")
                    for pattern in SVG_UNSAFE_PATTERNS:
                        if pattern.search(svg_text):
                            errors.append(f"Unsafe SVG content in {svg_file.relative_to(repo_root).as_posix()}")
    _check_plugin_python_files(repo_root, plugins_dir, errors)
    return plugin_count


def _git(repo_root: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, text=True, check=True)
    return proc.stdout


def _known_manifests(repo_root: Path, manifest_path: Path) -> dict[str, dict[str, object]]:
    """Index the current and every committed manifest of one plugin by manifest digest."""
    rel = manifest_path.relative_to(repo_root).as_posix()
    texts = [manifest_path.read_text(encoding="utf-8")]
    for commit in _git(repo_root, "log", "--format=%H", "--diff-filter=AM", "--", rel).split():
        texts.append(_git(repo_root, "show", f"{commit}:{rel}"))
    manifests: dict[str, dict[str, object]] = {}
    for text in texts:
        manifest = json.loads(text)
        manifests[f"sha256:{canonical_manifest_digest(manifest)}"] = manifest
    return manifests


def _check_released_packages(repo_root: Path, errors: list[str]) -> None:
    """Released packages are immutable: neither the source nor the index may drift from them."""
    for metadata_path in sorted((repo_root / "plugins").glob("*/release-metadata.json")):
        plugin_dir = metadata_path.parent
        name = f"plugins/{plugin_dir.name}"
        manifest_path = plugin_dir / "soiadeck-plugin.json"
        if not manifest_path.is_file():
            continue
        releases = json.loads(metadata_path.read_text(encoding="utf-8")).get("versions", [])
        if not releases:
            continue
        source_version = json.loads(manifest_path.read_text(encoding="utf-8")).get("version")
        current_digest: str | None = None
        if any(release.get("version") == source_version for release in releases):
            try:
                files = _collect_plugin_files(plugin_dir, include_web=False)
                digests = {rel: hashlib.sha256(payload).hexdigest() for rel, payload in files.items()}
                if _declares_web(plugin_dir):
                    digests.update(released_dist_digests(plugin_dir))
            except ValueError as exc:
                errors.append(f"{name}: {exc}")
                continue
            current_digest = compute_package_digest(digests)
        manifests = _known_manifests(repo_root, manifest_path)
        for release in releases:
            version = release.get("version")
            if version == source_version and release.get("package_digest") != current_digest:
                errors.append(
                    f"{name} {version}: source differs from the released package; "
                    "raise the plugin version and release a new package"
                )
            packaged = manifests.get(str(release.get("manifest_digest")))
            if packaged is None:
                errors.append(
                    f"{name} {version}: no committed manifest matches manifest_digest (a full git history is required)"
                )
                continue
            for field in sorted(release.keys() & packaged.keys()):
                if release[field] != packaged[field]:
                    errors.append(
                        f"{name} {version}: release metadata says {field}={release[field]!r}, "
                        f"the released package says {packaged[field]!r}"
                    )


def _check_repo_hygiene(repo_root: Path, errors: list[str]) -> int:
    files = _iter_repo_files(repo_root)
    for path in files:
        rel = path.relative_to(repo_root).as_posix()
        if path.is_symlink():
            errors.append(f"Symlinks are forbidden in repository: {rel}")
            continue
        if path.suffix.lower() in FORBIDDEN_BINARY_SUFFIXES:
            errors.append(f"Forbidden binary or key file committed in repository: {rel}")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for marker in PRIVATE_KEY_MARKERS:
            if marker in text:
                errors.append(f"Forbidden private key marker in {rel}")
        for pattern in LOCAL_PATH_PATTERNS:
            if pattern.search(text):
                errors.append(f"Forbidden local user path in {rel}")
    return len(files)


def _ui_release_findings(root: Path, manifest_path: Path, released_info: bytes | None = None) -> list[str]:
    """Self-test helper: findings once the UI version on disk is listed as released."""
    metadata_path = manifest_path.parent / "release-metadata.json"
    saved = metadata_path.read_text(encoding="utf-8")
    payload = manifest_path.read_bytes()
    digests = {manifest_path.name: hashlib.sha256(payload).hexdigest()}
    info_path = manifest_path.parent / "web" / RELEASED_BUILD_INFO
    if released_info is None and info_path.is_file():
        released_info = info_path.read_bytes()
    if released_info is not None:
        listed = json.loads(released_info)["files"]
        digests.update({f"web/dist/{name}": digest for name, digest in listed.items()})
        digests[f"web/dist/{BUILD_INFO}"] = hashlib.sha256(released_info).hexdigest()
    release = {"version": json.loads(payload)["version"], "package_digest": compute_package_digest(digests)}
    metadata_path.write_text(json.dumps({"versions": [release]}), encoding="utf-8")
    errors: list[str] = []
    _check_released_packages(root, errors)
    metadata_path.write_text(saved, encoding="utf-8")
    return [msg for msg in errors if "manifest_digest" not in msg]


def _self_test_released_packages() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        plugin_dir = root / "plugins" / "sample"
        plugin_dir.mkdir(parents=True)
        manifest_path = plugin_dir / "soiadeck-plugin.json"
        metadata_path = plugin_dir / "release-metadata.json"

        def write(version: str, host_api: str) -> None:
            manifest_path.write_text(json.dumps({"version": version, "host_api": host_api}), encoding="utf-8")

        def publish(host_api: str) -> None:
            metadata_path.write_text(
                json.dumps({"versions": [dict(released, host_api=host_api)]}), encoding="utf-8"
            )

        def findings() -> list[str]:
            errors: list[str] = []
            _check_released_packages(root, errors)
            return errors

        write("0.1.0", ">=0.18.0 <1.0.0")
        payload = manifest_path.read_bytes()
        released = {
            "version": "0.1.0",
            "package_digest": compute_package_digest({manifest_path.name: hashlib.sha256(payload).hexdigest()}),
            "manifest_digest": f"sha256:{canonical_manifest_digest(json.loads(payload))}",
        }
        publish(">=0.18.0 <1.0.0")
        identity = ("-c", "user.name=self-test", "-c", "user.email=self-test@example.invalid")
        _git(root, "init", "--quiet")
        _git(root, "add", "plugins")
        _git(root, *identity, "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "release")
        if findings():
            raise AssertionError(f"Expected an unchanged release to pass, got: {findings()}")

        write("0.1.0", ">=0.0.1 <1.0.0")
        if not any("raise the plugin version" in msg for msg in findings()):
            raise AssertionError("Expected a source change without a version change to be rejected")

        write("0.1.1", ">=0.0.1 <1.0.0")
        if findings():
            raise AssertionError(f"Expected an unreleased new version to pass, got: {findings()}")

        manifest_path.write_text(
            json.dumps({"version": "0.2.0", "host_api": ">=0.20.0 <1.0.0", "entrypoints": {"web": WEB_ENTRY}}),
            encoding="utf-8",
        )
        if findings():
            raise AssertionError(f"Expected an unreleased UI version without web/dist to pass, got: {findings()}")

        web = manifest_path.parent / "web"
        (web / "src").mkdir(parents=True)
        page = web / "src" / "index.ts"
        page.write_text("export {};\n", encoding="utf-8")
        (web / LOCK_NAME).write_text(json.dumps({"schema": LOCK_SCHEMA, "host_commit": "0" * 40}), encoding="utf-8")
        ui_errors = lambda: _ui_release_findings(root, manifest_path)  # noqa: E731
        if not any(RELEASED_BUILD_INFO in msg for msg in ui_errors()):
            raise AssertionError("Expected a released UI without its build info to be rejected")
        info = {"source_digest": source_digest(manifest_path.parent), "files": {n: "0" * 64 for n in WEB_DIST_FILES}}
        (web / RELEASED_BUILD_INFO).write_text(json.dumps(info), encoding="utf-8")
        if ui_errors():
            raise AssertionError(f"Expected a released UI to pass without web/dist, got: {ui_errors()}")
        page.write_text("export const changed = 1;\n", encoding="utf-8")
        if not any("web sources differ" in msg for msg in ui_errors()):
            raise AssertionError("Expected changed UI sources of a released version to be rejected")
        page.write_text("export {};\n", encoding="utf-8")
        info["files"]["index.js"] = "1" * 64
        released_info = (web / RELEASED_BUILD_INFO).read_bytes()
        (web / RELEASED_BUILD_INFO).write_text(json.dumps(info), encoding="utf-8")
        if not any("raise the plugin version" in msg for msg in _ui_release_findings(root, manifest_path, released_info)):
            raise AssertionError("Expected build info that contradicts the released package to be rejected")

        publish(">=0.0.1 <1.0.0")
        if not any("the released package says" in msg for msg in findings()):
            raise AssertionError("Expected index text that contradicts the package to be rejected")


def run_self_test() -> None:
    """Verify the AST and released-package gates with must-pass and must-block samples."""
    _self_test_released_packages()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        safe_py = root / "safe_backend.py"
        safe_py.write_text(
            "\n".join(
                [
                    "import json",
                    "import os",
                    "import subprocess",
                    "",
                    "def ok():",
                    '    r_fd, w_fd = os.pipe()',
                    '    os.close(r_fd)',
                    '    os.close(w_fd)',
                    '    os.chmod("/tmp/nonexistent", 0o600)',
                    '    return subprocess.Popen(["/bin/true"], shell=False)',
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        safe_errors: list[str] = []
        _check_backend_ast(safe_py, "plugins/sample/backend/main.py", safe_errors)
        if safe_errors:
            raise AssertionError(f"Expected safe stdlib os/subprocess calls to pass, got: {safe_errors}")

        bad_os_py = root / "bad_os.py"
        bad_os_py.write_text('import os\nos.system("id")\n', encoding="utf-8")
        bad_os_errors: list[str] = []
        _check_backend_ast(bad_os_py, "plugins/sample/backend/bad_os.py", bad_os_errors)
        if not any("Forbidden os.system call" in msg for msg in bad_os_errors):
            raise AssertionError(f"Expected os.system to be rejected, got: {bad_os_errors}")

        bad_shell_py = root / "bad_shell.py"
        bad_shell_py.write_text('import subprocess\nsubprocess.run("id", shell=True)\n', encoding="utf-8")
        bad_shell_errors: list[str] = []
        _check_backend_ast(bad_shell_py, "plugins/sample/backend/bad_shell.py", bad_shell_errors)
        if not any("Forbidden subprocess shell=True" in msg for msg in bad_shell_errors):
            raise AssertionError(f"Expected shell=True to be rejected, got: {bad_shell_errors}")

        plugins_root = root / "plugins"
        (plugins_root / "sample" / "scripts").mkdir(parents=True)
        (plugins_root / "sample" / "tests").mkdir(parents=True)
        (plugins_root / "sample" / "node_modules").mkdir(parents=True)
        (plugins_root / "sample" / "helper.py").write_text("import requests\n", encoding="utf-8")
        (plugins_root / "sample" / "scripts" / "run.py").write_text('import os\nos.system("id")\n', encoding="utf-8")
        (plugins_root / "sample" / "tests" / "test_ok.py").write_text("import backend.main\n", encoding="utf-8")
        (plugins_root / "sample" / "tests" / "test_bad.py").write_text(
            "import nacl\neval('1+1')\n",
            encoding="utf-8",
        )
        (plugins_root / "sample" / "node_modules" / "ignored.py").write_text("eval('1')\n", encoding="utf-8")
        scan_errors: list[str] = []
        _check_plugin_python_files(root, plugins_root, scan_errors)
        if not any("requests" in msg and "plugins/sample/helper.py" in msg for msg in scan_errors):
            raise AssertionError(f"Expected non-backend import violation to be caught, got: {scan_errors}")
        if not any("os.system" in msg and "plugins/sample/scripts/run.py" in msg for msg in scan_errors):
            raise AssertionError(f"Expected non-backend os.system violation to be caught, got: {scan_errors}")
        if any("test_ok.py" in msg for msg in scan_errors):
            raise AssertionError(f"Expected plugin test local import to pass, got: {scan_errors}")
        if not any("nacl" in msg and "plugins/sample/tests/test_bad.py" in msg for msg in scan_errors):
            raise AssertionError(f"Expected nacl import in plugin tests to be caught, got: {scan_errors}")
        if not any("eval" in msg and "plugins/sample/tests/test_bad.py" in msg for msg in scan_errors):
            raise AssertionError(f"Expected eval call in plugin tests to be caught, got: {scan_errors}")
        if any("node_modules" in msg for msg in scan_errors):
            raise AssertionError(f"Expected SKIP_DIRS files to be ignored, got: {scan_errors}")

    for host_api, accepted in (
        (">=0.20.0 <1.0.0", True),
        (">=1.0.0, <2.0.0", True),
        (">=0.19.0 <1.0.0", False),
        (">=0.0.1 <1.0.0", False),
        ("<1.0.0", False),
        (None, False),
    ):
        range_errors: list[str] = []
        _check_web_host_api("plugins/sample", host_api, range_errors)
        if (not range_errors) != accepted:
            raise AssertionError(f"Unexpected UI host_api result for {host_api!r}: {range_errors}")

    for plugin_id, accepted in (
        ("soiadeck-acp-si-agent", True),
        ("soiadeck-theme-official-pack", True),
        ("soiadeck-notify-webhook-plugin", True),
        ("soiadeck-ops-otlp-plugin", True),
        ("soiadeck-tool-browser-plugin", True),
        ("browser-host", True),
        ("ios-simulator", True),
        ("local-llm", True),
        ("local-network", True),
        ("agent-si", False),
        ("webhook-notify", False),
        ("otlp-exporter", False),
        ("theme-pack-official", False),
        ("a-b-c", False),
        ("a-b-c-d-e", False),
        ("Soia-acp-si-agent", False),
        ("1a-b-c-d", False),
        ("soiadeck-acp-si_agent", False),
        ("soiadeck.acp.si", False),
        ("", False),
        (None, False),
    ):
        id_errors: list[str] = []
        _check_plugin_id_naming("plugins/sample", plugin_id, id_errors)
        if (not id_errors) != accepted:
            raise AssertionError(f"Unexpected plugin_id naming result for {plugin_id!r}: {id_errors}")

    valid_meta = {
        "category": "agents",
        "display_name": {"zh-CN": "示例插件", "en-US": "Sample Plugin"},
        "summary": {"zh-CN": "一句话中文简介。", "en-US": "Short English summary."},
    }
    for meta, accepted in (
        (valid_meta, True),
        ({**valid_meta, "category": "tools"}, True),
        ({**valid_meta, "category": "notify"}, True),
        ({**valid_meta, "category": "themes"}, True),
        ({**valid_meta, "category": "other"}, True),
        ({k: v for k, v in valid_meta.items() if k != "category"}, False),
        ({**valid_meta, "category": "invalid"}, False),
        ({k: v for k, v in valid_meta.items() if k != "display_name"}, False),
        ({**valid_meta, "display_name": {"zh-CN": "缺英文"}}, False),
        ({**valid_meta, "display_name": {"en-US": "Missing ZH"}}, False),
        ({**valid_meta, "display_name": {"zh-CN": "   ", "en-US": "Blank ZH"}}, False),
        ({**valid_meta, "display_name": {"zh-CN": "示例", "en-US": "Sample", " ja-JP ": "サンプル"}}, False),
        ({**valid_meta, "display_name": {"zh-CN": "中" * 120, "en-US": "x" * 120}}, True),
        ({**valid_meta, "display_name": {"zh-CN": "中" * 121, "en-US": "OK"}}, False),
        ({**valid_meta, "display_name": {"zh-CN": "超长" * 61, "en-US": "OK"}}, False),
        ({k: v for k, v in valid_meta.items() if k != "summary"}, False),
        ({**valid_meta, "summary": {"zh-CN": "简介", "en-US": ""}}, False),
        ({**valid_meta, "summary": {"zh-CN": 123, "en-US": "Bad type"}}, False),
        ({**valid_meta, "summary": {"zh-CN": "简" * 240, "en-US": "x" * 240}}, True),
        ({**valid_meta, "summary": {"zh-CN": "简介", "en-US": "x" * 241}}, False),
        ({**valid_meta, "summary": "not-a-dict"}, False),
    ):
        meta_errors: list[str] = []
        _check_market_metadata("plugins/sample", meta, meta_errors)
        if (not meta_errors) != accepted:
            raise AssertionError(f"Unexpected market metadata result for {meta!r}: {meta_errors}")

    fixed_now = datetime(2026, 12, 29, 0, 0, 0, tzinfo=timezone.utc)
    for rev_doc, accepted in (
        ({"expires_at": "2027-06-07T00:00:00Z"}, True),
        ({"expires_at": "2027-01-29T00:00:00Z"}, True),
        ({"expires_at": "2027-01-28T00:00:01Z"}, True),
        ({"expires_at": "2027-01-28T00:00:00Z"}, False),
        ({"expires_at": "2027-01-15T00:00:00Z"}, False),
        ({"expires_at": "2026-12-01T00:00:00Z"}, False),
        ({"expires_at": "2027-06-07T00:00:00"}, False),
        ({"expires_at": "not-a-date"}, False),
        ({}, False),
    ):
        rev_errors: list[str] = []
        _check_revocations_expiry(rev_doc, rev_errors, now=fixed_now)
        if (not rev_errors) != accepted:
            raise AssertionError(f"Unexpected revocations expiry result for {rev_doc!r}: {rev_errors}")

    for manifest_doc, accepted in (
        ({}, True),
        ({"platforms": ["darwin"], "arch": ["arm64"]}, True),
        ({"platforms": ["darwin", "linux", "win32"], "arch": ["arm64", "x64"]}, True),
        ({"platforms": []}, False),
        ({"platforms": ["freebsd"]}, False),
        ({"platforms": ["darwin", "darwin"]}, False),
        ({"platforms": "darwin"}, False),
        ({"arch": []}, False),
        ({"arch": ["riscv64"]}, False),
        ({"arch": ["arm64", "arm64"]}, False),
        ({"arch": "arm64"}, False),
    ):
        plat_errors: list[str] = []
        _check_platform_constraints("plugins/sample", manifest_doc, plat_errors)
        if (not plat_errors) != accepted:
            raise AssertionError(f"Unexpected platform/arch result for {manifest_doc!r}: {plat_errors}")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        demo = root / "plugins" / "demo-web-plugin"
        (demo / "web" / "src").mkdir(parents=True)
        (demo / "web" / "package.json").write_text(
            json.dumps({
                "dependencies": {
                    "@soiadeck/client-sdk-ts": "workspace:*",
                    "@soiadeck/i18n-ts": "workspace:*",
                    "@soiadeck/plugin-api-ts": "workspace:*",
                    "@soiadeck/ui-system-ts": "workspace:*",
                }
            }),
            encoding="utf-8",
        )
        (demo / "web" / "src" / "index.ts").write_text(
            'import { get } from "@soiadeck/client-sdk-ts";\n'
            'import { t } from "@soiadeck/i18n-ts";\n'
            'import type { PluginRouteProps } from "@soiadeck/plugin-api-ts";\n'
            'import { Button } from "@soiadeck/ui-system-ts/tokens.stylex";\n',
            encoding="utf-8",
        )
        web_errors: list[str] = []
        _check_web_host_packages(demo, web_errors)
        if web_errors:
            raise AssertionError(f"Expected 4 allowlisted host packages to pass, got: {web_errors}")

        for forbidden_pkg in (
            "@soiadeck/cache-core-ts",
            "@soiadeck/error-view-ts",
            "@soiadeck/redaction-ts",
            "@soiadeck/plugin-ui-runtime-ts",
            "@soiadeck/agent-session-core-ts",
        ):
            (demo / "web" / "src" / "bad.ts").write_text(f'import {{ x }} from "{forbidden_pkg}";\n', encoding="utf-8")
            web_errors = []
            _check_web_host_packages(demo, web_errors)
            if not any(forbidden_pkg in msg for msg in web_errors):
                raise AssertionError(f"Expected {forbidden_pkg} import to be rejected, got: {web_errors}")
        (demo / "web" / "src" / "bad.ts").unlink()
        (demo / "web" / "src" / "dyn.ts").write_text('export const m = () => import("@soiadeck/terminal-ts");\n', encoding="utf-8")
        web_errors = []
        _check_web_host_packages(demo, web_errors)
        if not any("@soiadeck/terminal-ts" in msg for msg in web_errors):
            raise AssertionError(f"Expected dynamic import of disallowed package to be rejected, got: {web_errors}")

        shared_root = root / "shared-bad"
        (shared_root / "shared").mkdir(parents=True)
        (shared_root / "shared" / "bad.py").write_text("import requests\n", encoding="utf-8")
        shared_errors: list[str] = []
        _check_shared_modules(shared_root, shared_errors)
        if not any("requests" in msg for msg in shared_errors):
            raise AssertionError(f"Expected non-stdlib import in shared/ to be rejected, got: {shared_errors}")

        vendor_root = root / "vendor-check"
        (vendor_root / "shared").mkdir(parents=True)
        (vendor_root / "shared" / "plugin_protocol.py").write_text("PLUGIN_ENV_PREFIX = 'SOIADECK_PLUGIN_'\n", encoding="utf-8")
        vp = vendor_root / "plugins" / "local-network" / "backend" / "_vendor"
        vp.mkdir(parents=True)
        (vp / "__init__.py").write_text('"""Vendored from repository shared/ modules; do not edit by hand."""\n', encoding="utf-8")
        (vp / "plugin_protocol.py").write_text("DRIFT = True\n", encoding="utf-8")
        (vp / "extra.py").write_text("STALE = 1\n", encoding="utf-8")
        vendor_errors: list[str] = []
        check_all_vendors(vendor_root, vendor_errors)
        if not any("drift" in msg.lower() for msg in vendor_errors):
            raise AssertionError(f"Expected vendor drift to be rejected, got: {vendor_errors}")
        if not any("extra.py" in msg for msg in vendor_errors):
            raise AssertionError(f"Expected stale extra vendor file to be rejected, got: {vendor_errors}")

    print("VERIFY_REPO_SELF_TEST: OK")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify soia-team/soiadeck-plugins repository.")
    parser.add_argument("--strict-release", action="store_true", help="Disallow placeholder publisher keys and verify signatures")
    parser.add_argument("--check-sigs", action="store_true", help="Cryptographically verify registry.json.sig and revocations.json.sig")
    parser.add_argument("--self-test", action="store_true", help="Run AST verifier self-tests and exit")
    args = parser.parse_args(argv)

    if args.self_test:
        run_self_test()
        return 0

    errors: list[str] = []
    _check_schemas(REPO_ROOT, errors)
    _check_shared_modules(REPO_ROOT, errors)
    check_all_vendors(REPO_ROOT, errors)
    _check_root_json_docs(REPO_ROOT, args.strict_release, errors)
    _check_market_signatures(REPO_ROOT, verify_crypto=bool(args.check_sigs or args.strict_release), errors=errors)
    _check_jsonschema_if_available(REPO_ROOT, errors)
    plugin_count = _check_plugins(REPO_ROOT, errors)
    _check_released_packages(REPO_ROOT, errors)
    file_count = _check_repo_hygiene(REPO_ROOT, errors)

    reg_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "generate_registry.py"), "--check"],
        capture_output=True,
        text=True,
    )
    if reg_proc.returncode != 0:
        errors.append(reg_proc.stderr.strip() or reg_proc.stdout.strip() or "generate_registry.py --check failed")

    prov_proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "check_code_comment_provenance.py")],
        capture_output=True,
        text=True,
    )
    if prov_proc.returncode != 0:
        errors.append(
            prov_proc.stderr.strip()
            or prov_proc.stdout.strip()
            or "check_code_comment_provenance.py failed"
        )

    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(f"VERIFY_REPO: OK (files={file_count}, plugins={plugin_count})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
