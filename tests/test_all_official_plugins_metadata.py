"""Unified metadata, five-locale, platform, and vector SVG checks for all official plugins."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGINS_DIR = REPO_ROOT / "plugins"
SCHEMAS_DIR = REPO_ROOT / "schemas"

LEGACY_PLUGINS = (
    "browser-host",
    "ios-simulator",
    "local-llm",
    "local-network",
)
FOUR_SEGMENT_PLUGINS = (
    "soiadeck-acp-copilot-agent",
    "soiadeck-acp-cursor-agent",
    "soiadeck-acp-gemini-agent",
    "soiadeck-acp-grok-agent",
    "soiadeck-acp-hermes-agent",
    "soiadeck-acp-kimi-agent",
    "soiadeck-acp-opencode-agent",
    "soiadeck-acp-qoder-agent",
    "soiadeck-acp-qwen-agent",
    "soiadeck-acp-si-agent",
    "soiadeck-notify-webhook-plugin",
    "soiadeck-ops-otlp-plugin",
    "soiadeck-theme-official-pack",
)
ALL_EXPECTED_PLUGINS = tuple(sorted((*LEGACY_PLUGINS, *FOUR_SEGMENT_PLUGINS)))
LEGACY_PLUGIN_SET = frozenset(LEGACY_PLUGINS)

FIVE_LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE")
LEGACY_MANIFEST_LOCALES = ("zh-CN", "en-US")
ALLOWED_CATEGORIES = frozenset({"agents", "tools", "notify", "themes", "other"})
ALLOWED_PLATFORMS = frozenset({"darwin", "win32", "linux"})
ALLOWED_ARCH = frozenset({"arm64", "x64"})
MAX_DISPLAY_NAME_LEN = 120
MAX_SUMMARY_LEN = 240
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
SHA256_HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")
FOUR_SEGMENT_PATTERN = re.compile(r"^[a-z][a-z0-9]*-[a-z][a-z0-9]*-[a-z][a-z0-9]*-[a-z][a-z0-9]*$")
PLACEHOLDER_PATTERN = re.compile(r"\b(?:TODO|TBD|FIXME|XXX|PLACEHOLDER|Lorem\s+ipsum)\b", re.IGNORECASE)
LOCAL_PATH_PATTERNS = (
    re.compile(r"/Us" + r"ers/[A-Za-z0-9._-]+"),
    re.compile(r"C:\\Us" + r"ers\\[A-Za-z0-9._-]+"),
)
FORBIDDEN_SVG_TAGS = frozenset({
    "script",
    "foreignobject",
    "image",
    "iframe",
    "object",
    "embed",
    "link",
    "audio",
    "video",
    "canvas",
})
URI_ATTR_NAMES = frozenset({"href", "src", "action", "formaction", "poster", "background", "data"})
CSS_URL_PATTERN = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
UNSAFE_SCHEME_PATTERN = re.compile(r"(?:https?://|javascript:|vbscript:|data:|file:|@import)", re.IGNORECASE)
DTD_PATTERN = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _load_json(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return data


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _split_namespace(tag: str) -> tuple[str | None, str]:
    if tag.startswith("{") and "}" in tag:
        ns, local = tag[1:].split("}", 1)
        return ns, local
    return None, tag


def _build_validator(schema_name: str, extra_schema_names: tuple[str, ...] = ()):
    try:
        import jsonschema  # type: ignore
    except ImportError:
        return None
    schema = _load_json(SCHEMAS_DIR / schema_name)
    extras = [_load_json(SCHEMAS_DIR / name) for name in extra_schema_names]
    if not extras:
        return jsonschema.Draft202012Validator(schema)
    try:
        from referencing import Registry, Resource  # type: ignore

        resources = [(schema["$id"], Resource.from_contents(schema))]
        resources.extend((doc["$id"], Resource.from_contents(doc)) for doc in extras)
        return jsonschema.Draft202012Validator(schema, registry=Registry().with_resources(resources))
    except ImportError:
        store = {doc["$id"]: doc for doc in extras}
        resolver = jsonschema.RefResolver.from_schema(schema, store=store)
        return jsonschema.Draft202012Validator(schema, resolver=resolver)


def _discover_plugin_dirs(plugins_dir: Path) -> list[Path]:
    return sorted(child for child in plugins_dir.iterdir() if child.is_dir())


def _check_text_hygiene(label: str, text: str, errors: list[str]) -> None:
    if PLACEHOLDER_PATTERN.search(text):
        errors.append(f"{label} contains placeholder text")
    for pattern in LOCAL_PATH_PATTERNS:
        if pattern.search(text):
            errors.append(f"{label} leaks a local machine path")


def _validate_enum_list(
    label: str,
    value: object,
    allowed: frozenset[str],
    errors: list[str],
) -> None:
    if not isinstance(value, list) or not value:
        errors.append(f"{label} must be a non-empty array")
        return
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str) or item not in allowed:
            errors.append(f"{label} contains unsupported value {item!r}")
        elif item in seen:
            errors.append(f"{label} contains duplicate value {item!r}")
        else:
            seen.add(item)


def _validate_viewbox(label: str, viewbox: str | None, errors: list[str]) -> None:
    if not isinstance(viewbox, str) or not viewbox.strip():
        errors.append(f"{label} is missing viewBox")
        return
    parts = [part for part in re.split(r"[\s,]+", viewbox.strip()) if part]
    if len(parts) != 4:
        errors.append(f"{label} viewBox must have 4 numeric values, got {viewbox!r}")
        return
    try:
        nums = [float(part) for part in parts]
    except ValueError:
        errors.append(f"{label} viewBox contains non-numeric value: {viewbox!r}")
        return
    if not all(math.isfinite(num) for num in nums):
        errors.append(f"{label} viewBox values must be finite: {viewbox!r}")
        return
    if nums[2] <= 0 or nums[3] <= 0:
        errors.append(f"{label} viewBox width and height must be > 0, got {viewbox!r}")


def validate_svg_text(label: str, svg_text: str) -> list[str]:
    """Validate that an SVG document is safe, well-formed, pure-vector markup."""
    errors: list[str] = []
    if DTD_PATTERN.search(svg_text):
        errors.append(f"{label} must not contain DOCTYPE or ENTITY declarations")
        return errors
    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError as exc:
        errors.append(f"{label} is invalid XML: {exc}")
        return errors

    root_ns, root_tag = _split_namespace(root.tag)
    if root_tag != "svg" or root_ns not in (None, SVG_NAMESPACE):
        errors.append(f"{label} root element must be <svg>, got {root.tag!r}")
        return errors

    _validate_viewbox(label, root.attrib.get("viewBox"), errors)

    for elem in root.iter():
        tag_name = _local_name(elem.tag).lower()
        if tag_name in FORBIDDEN_SVG_TAGS:
            errors.append(f"{label} contains forbidden tag <{tag_name}>")
        for raw_attr, raw_val in elem.attrib.items():
            attr_name = _local_name(raw_attr).lower()
            val = raw_val.strip()
            if attr_name.startswith("on"):
                errors.append(f"{label} contains inline event handler '{attr_name}'")
            if attr_name in URI_ATTR_NAMES:
                if not val.startswith("#"):
                    errors.append(f"{label} contains non-local URI in '{attr_name}': {val!r}")
            for match in CSS_URL_PATTERN.finditer(val):
                ref = match.group(2).strip()
                if not ref.startswith("#"):
                    errors.append(f"{label} contains non-local url() reference: {ref!r}")
            if UNSAFE_SCHEME_PATTERN.search(val) or val.startswith("//"):
                errors.append(f"{label} contains unsafe scheme or external link in '{attr_name}'")
        for chunk in (elem.text, elem.tail):
            if chunk and (
                UNSAFE_SCHEME_PATTERN.search(chunk)
                or "<script" in chunk.lower()
                or re.search(r"(?<![a-zA-Z0-9:])//[a-zA-Z0-9.-]", chunk)
            ):
                errors.append(f"{label} contains unsafe inline text content")

    return errors


def _validate_safe_relative_path(label: str, plugin_dir: Path, raw_path: object) -> tuple[Path | None, list[str]]:
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None, [f"{label} icon_path must be a non-empty string"]
    if raw_path.startswith("/") or "\\" in raw_path:
        return None, [f"{label} icon_path must be a relative POSIX path: {raw_path!r}"]
    parts = PurePosixPath(raw_path).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        return None, [f"{label} icon_path must not contain traversal segments: {raw_path!r}"]
    root_resolved = plugin_dir.resolve()
    target = (plugin_dir / raw_path).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError:
        return None, [f"{label} icon_path escapes plugin directory: {raw_path!r}"]
    if not target.is_file():
        return None, [f"{label} icon_path target does not exist: {raw_path!r}"]
    return target, []


def _validate_icon_ref(label: str, plugin_dir: Path, obj: dict, errors: list[str]) -> None:
    has_path = "icon_path" in obj
    has_sha = "icon_sha256" in obj
    if not has_path and not has_sha:
        return
    if has_sha and not has_path:
        errors.append(f"{label} declares icon_sha256 without icon_path")
        return
    target, path_errors = _validate_safe_relative_path(label, plugin_dir, obj.get("icon_path"))
    errors.extend(path_errors)
    if target is None:
        return
    if target.suffix.lower() == ".svg":
        errors.extend(validate_svg_text(f"{label}({obj['icon_path']})", target.read_text(encoding="utf-8")))
    if has_sha:
        expected = obj.get("icon_sha256")
        if not isinstance(expected, str) or not SHA256_HEX_PATTERN.fullmatch(expected):
            errors.append(f"{label} icon_sha256 must be 64 lowercase hex characters")
            return
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual != expected:
            errors.append(f"{label} icon_sha256 mismatch: expected {expected}, got {actual}")


def validate_plugin_metadata(
    plugin_dir: Path,
    manifest: dict,
    registry_entry: dict | None,
    *,
    release_meta: dict | None = None,
    require_five_in_manifest: bool | None = None,
) -> list[str]:
    """Validate locales, category, platform metadata, and SVG icons for one plugin."""
    errors: list[str] = []
    plugin_id = plugin_dir.name
    label = f"plugins/{plugin_id}"

    if manifest.get("schema") != "soiadeck.plugin-manifest/v2":
        errors.append(f"{label} schema must be soiadeck.plugin-manifest/v2")
    if manifest.get("plugin_id") != plugin_id:
        errors.append(f"{label} plugin_id mismatch: {manifest.get('plugin_id')!r}")
    if plugin_id not in LEGACY_PLUGIN_SET and not FOUR_SEGMENT_PATTERN.fullmatch(plugin_id):
        errors.append(f"{label} plugin_id must follow 4-segment kebab-case naming")

    if require_five_in_manifest is None:
        # Legacy plugins keep their signed zh-CN/en-US manifest fields while shipping all 5 locale files.
        require_five_in_manifest = plugin_id not in LEGACY_PLUGIN_SET

    category = manifest.get("category")
    if not isinstance(category, str) or category not in ALLOWED_CATEGORIES:
        errors.append(f"{label} invalid category: {category!r}")

    if "platforms" in manifest:
        _validate_enum_list(f"{label} platforms", manifest["platforms"], ALLOWED_PLATFORMS, errors)
    if "arch" in manifest:
        _validate_enum_list(f"{label} arch", manifest["arch"], ALLOWED_ARCH, errors)
    for idx, contrib in enumerate(manifest.get("contributions", [])):
        if isinstance(contrib, dict):
            payload = contrib.get("payload")
            if isinstance(payload, dict) and "platforms" in payload:
                _validate_enum_list(
                    f"{label} contributions[{idx}].payload.platforms",
                    payload["platforms"],
                    ALLOWED_PLATFORMS,
                    errors,
                )

    mem_limit = manifest.get("memory_limit_mb")
    if mem_limit is not None and (isinstance(mem_limit, bool) or not isinstance(mem_limit, int) or not 1 <= mem_limit <= 512):
        errors.append(f"{label} memory_limit_mb must be an integer in [1, 512]")

    locales_cfg = manifest.get("locales")
    if not isinstance(locales_cfg, dict):
        errors.append(f"{label} missing locales configuration")
    else:
        default_locale = locales_cfg.get("default_locale")
        if default_locale not in FIVE_LOCALES:
            errors.append(f"{label} invalid default_locale: {default_locale!r}")
        supported = locales_cfg.get("supported_locales")
        if not isinstance(supported, list) or set(supported) != set(FIVE_LOCALES) or len(supported) != len(FIVE_LOCALES):
            errors.append(f"{label} supported_locales must list all 5 locales without duplicates: {supported!r}")
        resources = locales_cfg.get("resources")
        if not isinstance(resources, dict):
            errors.append(f"{label} locales.resources must be an object")
        else:
            for loc in FIVE_LOCALES:
                expected_res = f"locales/{loc}.json"
                if resources.get(loc) != expected_res:
                    errors.append(f"{label} locales.resources[{loc!r}] must be {expected_res!r}")

    display_name_key = manifest.get("display_name_key")
    description_key = manifest.get("description_key")
    locale_docs: dict[str, dict] = {}
    for loc in FIVE_LOCALES:
        loc_path = plugin_dir / "locales" / f"{loc}.json"
        if not loc_path.is_file():
            errors.append(f"{label} missing locale file locales/{loc}.json")
            continue
        try:
            doc = _load_json(loc_path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{label} invalid locale file locales/{loc}.json: {exc}")
            continue
        locale_docs[loc] = doc
        for key_name in (display_name_key, description_key):
            val = doc.get(key_name) if isinstance(key_name, str) else None
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{label} locales/{loc}.json missing non-empty {key_name!r}")
            else:
                _check_text_hygiene(f"{label} locales/{loc}.json[{key_name}]", val, errors)

    required_manifest_locales = FIVE_LOCALES if require_five_in_manifest else LEGACY_MANIFEST_LOCALES
    for field, max_len in (("display_name", MAX_DISPLAY_NAME_LEN), ("summary", MAX_SUMMARY_LEN)):
        mapping = manifest.get(field)
        if not isinstance(mapping, dict):
            errors.append(f"{label} {field} must be a localized text object")
            continue
        for loc in required_manifest_locales:
            if loc not in mapping:
                errors.append(f"{label} {field} missing required locale {loc!r}")
        for loc, text in mapping.items():
            if loc not in FIVE_LOCALES:
                errors.append(f"{label} {field} contains unsupported locale {loc!r}")
                continue
            if not isinstance(text, str) or not text.strip():
                errors.append(f"{label} {field}[{loc!r}] must be a non-empty string")
                continue
            if len(text) > max_len:
                errors.append(f"{label} {field}[{loc!r}] exceeds max length {max_len}")
            _check_text_hygiene(f"{label} {field}[{loc}]", text, errors)
            if field == "display_name" and loc in locale_docs and isinstance(display_name_key, str):
                if locale_docs[loc].get(display_name_key) != text:
                    errors.append(f"{label} display_name[{loc}] differs from locales/{loc}.json[{display_name_key}]")

    if registry_entry is None:
        errors.append(f"{label} missing from registry.json")
    else:
        for field in ("plugin_id", "kind", "trust_tier", "runtime", "category", "display_name_key", "description_key", "display_name", "summary"):
            if registry_entry.get(field) != manifest.get(field):
                errors.append(f"{label} registry.json mismatch on {field!r}")
        for optional_field in ("platforms", "arch", "memory_limit_mb"):
            if optional_field in registry_entry and registry_entry.get(optional_field) != manifest.get(optional_field):
                errors.append(f"{label} registry.json mismatch on {optional_field!r}")
        _validate_icon_ref(f"{label} registry", plugin_dir, registry_entry, errors)
        for idx, ver_entry in enumerate(registry_entry.get("versions", [])):
            if isinstance(ver_entry, dict):
                _validate_icon_ref(f"{label} registry.versions[{idx}]", plugin_dir, ver_entry, errors)

    _validate_icon_ref(f"{label} manifest", plugin_dir, manifest, errors)
    for idx, contrib in enumerate(manifest.get("contributions", [])):
        if isinstance(contrib, dict):
            _validate_icon_ref(f"{label} contributions[{idx}]", plugin_dir, contrib, errors)
    if release_meta is not None:
        _validate_icon_ref(f"{label} release-metadata", plugin_dir, release_meta, errors)
        for idx, ver_entry in enumerate(release_meta.get("versions", [])):
            if isinstance(ver_entry, dict):
                _validate_icon_ref(f"{label} release-metadata.versions[{idx}]", plugin_dir, ver_entry, errors)

    assets_dir = plugin_dir / "assets"
    asset_svgs = sorted(assets_dir.rglob("*.svg")) if assets_dir.is_dir() else []
    if not asset_svgs:
        errors.append(f"{label} missing pure-vector SVG icon under assets/")
    for svg_path in asset_svgs:
        rel = svg_path.relative_to(plugin_dir).as_posix()
        errors.extend(validate_svg_text(f"{label}/{rel}", svg_path.read_text(encoding="utf-8")))

    themes_dir = plugin_dir / "themes"
    if themes_dir.is_dir():
        for svg_path in sorted(themes_dir.rglob("*.svg")):
            rel = svg_path.relative_to(plugin_dir).as_posix()
            errors.extend(validate_svg_text(f"{label}/{rel}", svg_path.read_text(encoding="utf-8")))

    return errors


def _write_minimal_valid_plugin(
    root: Path,
    plugin_id: str = "soiadeck-test-sample-plugin",
    *,
    svg_text: str = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" fill="#000"/></svg>',
    omit_locale: str | None = None,
    manifest_overrides: dict | None = None,
    registry_overrides: dict | None = None,
    with_icon_contrib: bool = False,
    icon_sha_override: str | None = None,
) -> tuple[Path, dict, dict]:
    plugin_dir = root / "plugins" / plugin_id
    (plugin_dir / "locales").mkdir(parents=True)
    (plugin_dir / "assets").mkdir(parents=True)
    icon_rel = "assets/sample-icon.svg"
    icon_path = plugin_dir / icon_rel
    icon_path.write_text(svg_text, encoding="utf-8")
    icon_sha = hashlib.sha256(icon_path.read_bytes()).hexdigest()

    display_name = {loc: f"Sample {loc}" for loc in FIVE_LOCALES}
    summary = {loc: f"Summary {loc}" for loc in FIVE_LOCALES}
    for loc in FIVE_LOCALES:
        if loc == omit_locale:
            continue
        (plugin_dir / "locales" / f"{loc}.json").write_text(
            json.dumps({
                "plugins.sample.title": display_name[loc],
                "plugins.sample.description": f"Description {loc}",
            }, ensure_ascii=False),
            encoding="utf-8",
        )

    contributions: list[dict] = [{
        "contribution_id": "sample.command",
        "contribution_type": "command",
        "resource_id": "sample.resource",
    }]
    if with_icon_contrib:
        contributions[0]["icon_path"] = icon_rel
        contributions[0]["icon_sha256"] = icon_sha_override if icon_sha_override is not None else icon_sha

    manifest: dict = {
        "schema": "soiadeck.plugin-manifest/v2",
        "plugin_id": plugin_id,
        "kind": "product",
        "version": "0.1.0",
        "api_version": "soiadeck.plugin/v2",
        "host_api": ">=0.18.0 <1.0.0",
        "display_name_key": "plugins.sample.title",
        "description_key": "plugins.sample.description",
        "category": "tools",
        "display_name": display_name,
        "summary": summary,
        "trust_tier": "verified-market",
        "runtime": "none",
        "dependencies": [],
        "optional_capabilities": [],
        "provides_capabilities": [],
        "required_platform_capabilities": [],
        "requires": [],
        "provides": [],
        "interfaces": [],
        "settings_schema": {"type": "object", "properties": {}},
        "entrypoints": {"web": ""},
        "children": [],
        "contributions": contributions,
        "storage": {
            "namespace": plugin_id,
            "migration_version": 1,
            "config_schema_version": 1,
            "blob_classes": [],
        },
        "locales": {
            "default_locale": "zh-CN",
            "supported_locales": list(FIVE_LOCALES),
            "resources": {loc: f"locales/{loc}.json" for loc in FIVE_LOCALES},
        },
        "lifecycle": {
            "state_model": "soiadeck.plugin-lifecycle/v1",
            "initial_state": "discovered",
        },
    }
    if manifest_overrides:
        manifest.update(manifest_overrides)

    registry_entry: dict = {
        "plugin_id": manifest["plugin_id"],
        "kind": manifest["kind"],
        "trust_tier": manifest["trust_tier"],
        "runtime": manifest["runtime"],
        "display_name_key": manifest["display_name_key"],
        "description_key": manifest["description_key"],
        "category": manifest["category"],
        "display_name": manifest["display_name"],
        "summary": manifest["summary"],
        "latest_version": manifest["version"],
        "versions": [],
    }
    if registry_overrides:
        registry_entry.update(registry_overrides)
    return plugin_dir, manifest, registry_entry


class AllOfficialPluginsMetadataTest(unittest.TestCase):
    def test_catalog_inventory_and_registry_match_all_17_plugins(self) -> None:
        plugin_dirs = _discover_plugin_dirs(PLUGINS_DIR)
        discovered_ids = [path.name for path in plugin_dirs]
        self.assertEqual(len(discovered_ids), 17)
        self.assertEqual(discovered_ids, list(ALL_EXPECTED_PLUGINS))

        registry = _load_json(REPO_ROOT / "registry.json")
        reg_ids = sorted(entry["plugin_id"] for entry in registry["plugins"])
        self.assertEqual(reg_ids, discovered_ids)

        reg_validator = _build_validator("registry.schema.json")
        if reg_validator is not None:
            self.assertEqual([exc.message for exc in reg_validator.iter_errors(registry)], [])

    def test_all_discovered_plugins_pass_unified_metadata_and_icon_checks(self) -> None:
        registry = _load_json(REPO_ROOT / "registry.json")
        reg_by_id = {entry["plugin_id"]: entry for entry in registry["plugins"]}
        manifest_validator = _build_validator(
            "plugin-manifest-v2.schema.json",
            ("capability-descriptor.schema.json",),
        )

        plugin_dirs = _discover_plugin_dirs(PLUGINS_DIR)
        self.assertTrue(plugin_dirs)
        for plugin_dir in plugin_dirs:
            with self.subTest(plugin_id=plugin_dir.name):
                manifest = _load_json(plugin_dir / "soiadeck-plugin.json")
                release_meta_path = plugin_dir / "release-metadata.json"
                release_meta = _load_json(release_meta_path) if release_meta_path.is_file() else None
                errors = validate_plugin_metadata(
                    plugin_dir,
                    manifest,
                    reg_by_id.get(plugin_dir.name),
                    release_meta=release_meta,
                )
                self.assertEqual(errors, [], f"Metadata errors for {plugin_dir.name}: {errors}")

                if manifest_validator is not None:
                    schema_errors = [exc.message for exc in manifest_validator.iter_errors(manifest)]
                    self.assertEqual(schema_errors, [], f"Schema errors for {plugin_dir.name}: {schema_errors}")

    def test_negative_self_tests_block_missing_locales_unsafe_svgs_and_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ok_dir, ok_manifest, ok_reg = _write_minimal_valid_plugin(
                root / "ok",
                with_icon_contrib=True,
                manifest_overrides={"platforms": ["darwin", "linux"], "arch": ["arm64", "x64"]},
            )
            self.assertEqual(validate_plugin_metadata(ok_dir, ok_manifest, ok_reg), [])

            miss_loc_dir, miss_loc_manifest, miss_loc_reg = _write_minimal_valid_plugin(
                root / "miss-loc-file",
                omit_locale="de-DE",
            )
            miss_loc_errors = validate_plugin_metadata(miss_loc_dir, miss_loc_manifest, miss_loc_reg)
            self.assertTrue(any("locales/de-DE.json" in err for err in miss_loc_errors), miss_loc_errors)

            short_dn_dir, short_dn_manifest, short_dn_reg = _write_minimal_valid_plugin(
                root / "short-display-name",
                manifest_overrides={
                    "display_name": {"zh-CN": "Sample zh-CN", "en-US": "Sample en-US"},
                },
            )
            short_dn_errors = validate_plugin_metadata(short_dn_dir, short_dn_manifest, short_dn_reg)
            self.assertTrue(any("missing required locale 'ja-JP'" in err for err in short_dn_errors), short_dn_errors)

            no_icon_dir, no_icon_manifest, no_icon_reg = _write_minimal_valid_plugin(root / "no-icon")
            for svg_file in (no_icon_dir / "assets").glob("*.svg"):
                svg_file.unlink()
            no_icon_errors = validate_plugin_metadata(no_icon_dir, no_icon_manifest, no_icon_reg)
            self.assertTrue(any("missing pure-vector SVG icon" in err for err in no_icon_errors), no_icon_errors)

            bad_sha_dir, bad_sha_manifest, bad_sha_reg = _write_minimal_valid_plugin(
                root / "bad-sha",
                with_icon_contrib=True,
                icon_sha_override="0" * 64,
            )
            bad_sha_errors = validate_plugin_metadata(bad_sha_dir, bad_sha_manifest, bad_sha_reg)
            self.assertTrue(any("icon_sha256 mismatch" in err for err in bad_sha_errors), bad_sha_errors)

            traversal_dir, traversal_manifest, traversal_reg = _write_minimal_valid_plugin(
                root / "traversal",
                with_icon_contrib=True,
            )
            traversal_manifest["contributions"][0]["icon_path"] = "../escape.svg"
            traversal_errors = validate_plugin_metadata(traversal_dir, traversal_manifest, traversal_reg)
            self.assertTrue(any("traversal" in err for err in traversal_errors), traversal_errors)

            drift_dir, drift_manifest, drift_reg = _write_minimal_valid_plugin(
                root / "drift",
                manifest_overrides={"category": "notify", "platforms": ["freebsd"], "arch": ["arm64", "arm64"]},
                registry_overrides={"category": "tools"},
            )
            drift_errors = validate_plugin_metadata(drift_dir, drift_manifest, drift_reg)
            self.assertTrue(any("category" in err for err in drift_errors), drift_errors)
            self.assertTrue(any("platforms" in err for err in drift_errors), drift_errors)
            self.assertTrue(any("arch" in err for err in drift_errors), drift_errors)

        unsafe_svgs = (
            ("script", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><script>alert(1)</script></svg>', "<script>"),
            ("foreignObject", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><foreignObject/></svg>', "<foreignobject>"),
            ("image", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><image href="https://example.com/a.png"/></svg>', "<image>"),
            ("external-http", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><use href="http://example.com/i.svg#x"/></svg>', "non-local URI"),
            ("external-url", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" fill="url(https://example.com/g)"/></svg>', "non-local url()"),
            ("javascript", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><a href="javascript:alert(1)"><rect width="1" height="1"/></a></svg>', "unsafe scheme"),
            ("data-uri", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" style="fill:url(data:image/svg+xml;base64,AA==)"/></svg>', "unsafe scheme"),
            ("event-handler", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" onclick="alert(1)"/></svg>', "inline event handler"),
            ("missing-viewbox", '<svg xmlns="http://www.w3.org/2000/svg"><rect width="32" height="32"/></svg>', "missing viewBox"),
            ("bad-viewbox", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 0 32"><rect width="32" height="32"/></svg>', "must be > 0"),
            ("doctype", '<!DOCTYPE svg><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"/>', "DOCTYPE"),
            ("broken-xml", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect></svg>', "invalid XML"),
        )
        for case_name, svg_text, expected_marker in unsafe_svgs:
            with self.subTest(svg_case=case_name):
                svg_errors = validate_svg_text(f"sample/{case_name}.svg", svg_text)
                self.assertTrue(
                    any(expected_marker in err for err in svg_errors),
                    f"Expected marker {expected_marker!r} for {case_name!r}, got {svg_errors}",
                )


if __name__ == "__main__":
    unittest.main()
