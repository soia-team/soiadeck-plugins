"""Deep contract and negative-interception tests for the 10 official ACP agent plugins."""

from __future__ import annotations

import copy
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
REGISTRY_PATH = REPO_ROOT / "registry.json"

EXPECTED_ACP_AGENT_IDS = (
    "copilot",
    "cursor",
    "gemini",
    "grok",
    "hermes",
    "kimi",
    "opencode",
    "qoder",
    "qwen",
    "si",
)
EXPECTED_ACP_PLUGIN_IDS = tuple(sorted(f"soiadeck-acp-{agent_id}-agent" for agent_id in EXPECTED_ACP_AGENT_IDS))
ACP_PLUGIN_DIR_PATTERN = re.compile(r"^soiadeck-acp-([a-z][a-z0-9]*)-agent$")

FIVE_LOCALES = ("zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE")
MAX_DISPLAY_NAME_LEN = 120
MAX_SUMMARY_LEN = 240

SHA256_HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")
BARE_COMMAND_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_VERSION_PATTERN = re.compile(
    r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
ENV_VAR_NAME_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]*$")
MODE_KEY_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]*$")
WINDOWS_DRIVE_PATTERN = re.compile(r"^[A-Za-z]:[\\/]")
SHELL_INJECTION_PATTERN = re.compile(r"[;&|`$<>()\r\n\x00\t]|\s")
PLACEHOLDER_TEXT_PATTERN = re.compile(r"\b(?:TODO|TBD|FIXME|XXX|PLACEHOLDER|Lorem\s+ipsum)\b", re.IGNORECASE)
FORMAT_TOKEN_PATTERN = re.compile(r"\{[a-zA-Z0-9_.]+\}|%\([a-zA-Z0-9_]+\)[sd]|%[sd]")
PRIVATE_KEY_PATTERN = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
LOCAL_PATH_PATTERNS = (
    re.compile(r"/Us" + r"ers/[A-Za-z0-9._-]+"),
    re.compile(r"/ho" + r"me/[A-Za-z0-9._-]+"),
    re.compile(r"C:\\Us" + r"ers\\[A-Za-z0-9._-]+"),
)
HOST_SECRET_PREFIX_PATTERN = re.compile(r"\bSOIADECK_[A-Z0-9_]+\b")

CJK_PATTERN = re.compile(r"[\u4e00-\u9fff]")
KANA_PATTERN = re.compile(r"[\u3040-\u30ff]")
LATIN_PATTERN = re.compile(r"[A-Za-z]")

FORBIDDEN_LAUNCH_FLAGS = frozenset({
    "--allow-all",
    "--allow-all-paths",
    "--allow-all-tools",
    "--allow-all-urls",
    "--always-approve",
    "--api-key",
    "--approve-mcps",
    "--auth-token",
    "--auto",
    "--dangerously-skip-permissions",
    "--force",
    "--permission-mode",
    "--trust",
    "--yolo",
    "-f",
    "-k",
    "-y",
})
FORBIDDEN_TOP_LEVEL_MANIFEST_KEYS = frozenset({
    "remote_access",
    "sql_migrations",
    "custom_migrations",
    "private_key",
    "secret_key",
    "permissions",
})
ALLOWED_PLUGIN_FILE_EXTENSIONS = frozenset({".json", ".svg", ".md"})
FORBIDDEN_PLUGIN_DIR_NAMES = frozenset({
    "backend",
    "web",
    "scripts",
    "bin",
    "node_modules",
    "__pycache__",
})
ALLOWED_AUTH_MODES = frozenset({"vendor_login", "provider_keys", "interactive_only"})
ALLOWED_TIER_CLASSES = frozenset({"ask", "part", "none", "full"})
ALLOWED_CONFIRM_CLASSES = frozenset({"none", "class_a", "class_b"})
ALLOWED_BOOL_CAPABILITIES = frozenset({
    "allow_unadvertised_acp_mode",
    "attachment_outside_workspace",
    "audio",
    "balance",
    "compact",
    "cost",
    "effort_locked_by_agent",
    "file_attachments",
    "fork",
    "images",
    "interrupt_send",
    "isolated_home_notice",
    "list_models",
    "local_model_endpoint_override",
    "orchestration_tools",
    "permission_modes_facade",
    "plan",
    "plan_review",
    "questions",
    "quota_probe",
    "resume",
    "rewind",
    "session_delete",
    "session_goal",
    "session_permission_change",
    "steer",
    "subagents",
    "subscription_chip",
})
ENUM_CAPABILITIES = {
    "approvals": frozenset({"native", "none"}),
    "diffs": frozenset({"agent_reported", "none"}),
    "quota_mode": frozenset({"window", "none"}),
    "stream_granularity": frozenset({"token", "message"}),
    "usage": frozenset({"tokens", "context", "none"}),
    "usage_context": frozenset({"none", "live", "turn_end"}),
}

SVG_NAMESPACE = "http://www.w3.org/2000/svg"
ALLOWED_SVG_TAGS = frozenset({
    "svg",
    "g",
    "defs",
    "title",
    "desc",
    "path",
    "rect",
    "circle",
    "ellipse",
    "line",
    "polyline",
    "polygon",
    "lineargradient",
    "radialgradient",
    "stop",
    "clippath",
    "mask",
})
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
    "feimage",
    "style",
    "a",
    "use",
})
URI_ATTR_NAMES = frozenset({"href", "src", "action", "formaction", "poster", "background", "data"})
CSS_URL_PATTERN = re.compile(r"url\(\s*(['\"]?)(.*?)\1\s*\)", re.IGNORECASE)
UNSAFE_SCHEME_PATTERN = re.compile(r"(?:https?://|javascript:|vbscript:|data:|file:|@import)", re.IGNORECASE)
DTD_PATTERN = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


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


def discover_acp_agent_dirs(plugins_dir: Path) -> list[Path]:
    """Discover all official ACP agent plugin directories under plugins/."""
    discovered: set[Path] = set()
    for child in sorted(plugins_dir.iterdir()):
        if not child.is_dir():
            continue
        if ACP_PLUGIN_DIR_PATTERN.fullmatch(child.name):
            discovered.add(child)
            continue
        manifest_path = child / "soiadeck-plugin.json"
        if not manifest_path.is_file():
            continue
        try:
            manifest = _load_json(manifest_path)
        except (OSError, json.JSONDecodeError, ValueError):
            continue
        has_acp_contrib = any(
            isinstance(item, dict) and item.get("contribution_type") == "acp_agent_adapter"
            for item in manifest.get("contributions", [])
        )
        if manifest.get("category") == "agents" or has_acp_contrib:
            discovered.add(child)
    return sorted(discovered, key=lambda path: path.name)


def _check_text_hygiene(label: str, text: str, errors: list[str], *, check_placeholders: bool = True) -> None:
    if check_placeholders and PLACEHOLDER_TEXT_PATTERN.search(text):
        errors.append(f"{label} contains placeholder text")
    for pattern in LOCAL_PATH_PATTERNS:
        if pattern.search(text):
            errors.append(f"{label} leaks a local machine path")
    if PRIVATE_KEY_PATTERN.search(text):
        errors.append(f"{label} contains private key material")
    if HOST_SECRET_PREFIX_PATTERN.search(text):
        errors.append(f"{label} references host secret environment variable")


def _validate_safe_rel_path(
    label: str,
    plugin_dir: Path,
    raw_path: object,
    *,
    expected_suffix: str,
    errors: list[str],
) -> Path | None:
    if not isinstance(raw_path, str) or not raw_path.strip():
        errors.append(f"{label} must be a non-empty string")
        return None
    if raw_path.startswith("/") or "\\" in raw_path or WINDOWS_DRIVE_PATTERN.match(raw_path):
        errors.append(f"{label} must be a relative POSIX path: {raw_path!r}")
        return None
    parts = PurePosixPath(raw_path).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        errors.append(f"{label} must not contain traversal segments: {raw_path!r}")
        return None
    if not raw_path.endswith(expected_suffix):
        errors.append(f"{label} must end with {expected_suffix}: {raw_path!r}")
        return None
    root_resolved = plugin_dir.resolve()
    target = (plugin_dir / raw_path).resolve()
    try:
        target.relative_to(root_resolved)
    except ValueError:
        errors.append(f"{label} escapes plugin directory: {raw_path!r}")
        return None
    if not target.is_file():
        errors.append(f"{label} target file does not exist: {raw_path!r}")
        return None
    return target


def _validate_safe_arg_token(label: str, token: object, errors: list[str]) -> bool:
    if not isinstance(token, str) or not token:
        errors.append(f"{label} must be a non-empty string")
        return False
    if SHELL_INJECTION_PATTERN.search(token):
        errors.append(f"{label} contains unsafe shell or whitespace characters: {token!r}")
        return False
    if token.startswith("/") or WINDOWS_DRIVE_PATTERN.match(token) or "\\" in token:
        errors.append(f"{label} must not contain an absolute or backslash path: {token!r}")
        return False
    for pattern in LOCAL_PATH_PATTERNS:
        if pattern.search(token):
            errors.append(f"{label} leaks a local machine path: {token!r}")
            return False
    return True


def _validate_argv_list(
    label: str,
    argv: object,
    expected_command: str | None,
    errors: list[str],
) -> list[str] | None:
    if not isinstance(argv, list) or not argv:
        errors.append(f"{label} must be a non-empty array")
        return None
    ok = True
    for idx, token in enumerate(argv):
        if not _validate_safe_arg_token(f"{label}[{idx}]", token, errors):
            ok = False
    if not isinstance(argv[0], str) or not BARE_COMMAND_PATTERN.fullmatch(argv[0]):
        errors.append(f"{label}[0] must be a bare executable command name, got {argv[0]!r}")
        ok = False
    elif expected_command is not None and argv[0] != expected_command:
        errors.append(f"{label}[0] must match host_identity.command {expected_command!r}, got {argv[0]!r}")
        ok = False
    return list(argv) if ok else None


def _validate_unique_str_list(label: str, value: object, errors: list[str]) -> list[str] | None:
    if not isinstance(value, list):
        errors.append(f"{label} must be an array")
        return None
    seen: set[str] = set()
    result: list[str] = []
    for idx, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{label}[{idx}] must be a non-empty string")
            continue
        if item in seen:
            errors.append(f"{label} contains duplicate entry {item!r}")
            continue
        seen.add(item)
        result.append(item)
    return result


def validate_acp_svg_text(label: str, svg_text: str) -> list[str]:
    """Validate that an ACP agent icon is safe, well-formed, pure-vector SVG."""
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
    if root_tag != "svg" or root_ns != SVG_NAMESPACE:
        errors.append(f"{label} root element must be <svg> with SVG namespace, got {root.tag!r}")
        return errors

    viewbox = root.attrib.get("viewBox")
    if not isinstance(viewbox, str) or not viewbox.strip():
        errors.append(f"{label} is missing viewBox")
    else:
        parts = [part for part in re.split(r"[\s,]+", viewbox.strip()) if part]
        if len(parts) != 4:
            errors.append(f"{label} viewBox must have 4 numeric values, got {viewbox!r}")
        else:
            try:
                nums = [float(part) for part in parts]
            except ValueError:
                errors.append(f"{label} viewBox contains non-numeric value: {viewbox!r}")
            else:
                if not all(math.isfinite(num) for num in nums):
                    errors.append(f"{label} viewBox values must be finite: {viewbox!r}")
                elif nums[2] <= 0 or nums[3] <= 0:
                    errors.append(f"{label} viewBox width and height must be > 0, got {viewbox!r}")

    for elem in root.iter():
        tag_name = _local_name(elem.tag).lower()
        if tag_name in FORBIDDEN_SVG_TAGS:
            errors.append(f"{label} contains forbidden tag <{tag_name}>")
        elif tag_name not in ALLOWED_SVG_TAGS:
            errors.append(f"{label} contains disallowed non-vector tag <{tag_name}>")
        for raw_attr, raw_val in elem.attrib.items():
            attr_name = _local_name(raw_attr).lower()
            val = raw_val.strip()
            if attr_name.startswith("on"):
                errors.append(f"{label} contains inline event handler '{attr_name}'")
            if attr_name in URI_ATTR_NAMES:
                errors.append(f"{label} contains forbidden URI attribute '{attr_name}'")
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


def validate_acp_icon(
    label: str,
    plugin_dir: Path,
    agent_id: str,
    contrib: dict,
) -> list[str]:
    """Validate icon path, SHA-256 integrity, SVG safety, and absence of orphan SVGs."""
    errors: list[str] = []
    icon_rel = contrib.get("icon_path")
    expected_rel = f"assets/{agent_id}-icon.svg"
    if icon_rel != expected_rel:
        errors.append(f"{label} icon_path must be {expected_rel!r}, got {icon_rel!r}")
    target = _validate_safe_rel_path(
        f"{label} icon_path",
        plugin_dir,
        icon_rel,
        expected_suffix=".svg",
        errors=errors,
    )
    expected_sha = contrib.get("icon_sha256")
    if not isinstance(expected_sha, str) or not SHA256_HEX_PATTERN.fullmatch(expected_sha):
        errors.append(f"{label} icon_sha256 must be 64 lowercase hex characters")
    if target is not None:
        raw_bytes = target.read_bytes()
        if isinstance(expected_sha, str) and SHA256_HEX_PATTERN.fullmatch(expected_sha):
            actual_sha = hashlib.sha256(raw_bytes).hexdigest()
            if actual_sha != expected_sha:
                errors.append(f"{label} icon_sha256 mismatch: expected {expected_sha}, got {actual_sha}")
        try:
            svg_text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            errors.append(f"{label} icon is not valid UTF-8: {exc}")
        else:
            errors.extend(validate_acp_svg_text(f"{label}({icon_rel})", svg_text))

    assets_dir = plugin_dir / "assets"
    if assets_dir.is_dir():
        svgs = sorted(p.relative_to(plugin_dir).as_posix() for p in assets_dir.rglob("*.svg"))
        if svgs != [expected_rel]:
            errors.append(f"{label} assets SVGs must be exactly [{expected_rel!r}], got {svgs!r}")
    return errors


def _validate_permission_policy(
    label: str,
    policy: object,
    capabilities: dict,
    errors: list[str],
) -> dict[str, str]:
    if not isinstance(policy, dict):
        errors.append(f"{label} permission_policy must be an object")
        return {}
    raw_tiers = policy.get("tier_classes")
    if not isinstance(raw_tiers, dict) or not raw_tiers:
        errors.append(f"{label} permission_policy.tier_classes must be a non-empty object")
        return {}
    tier_classes: dict[str, str] = {}
    for tier, cls in raw_tiers.items():
        if not isinstance(tier, str) or not tier.strip():
            errors.append(f"{label} permission_policy.tier_classes contains empty tier key")
            continue
        if not isinstance(cls, str) or cls not in ALLOWED_TIER_CLASSES:
            errors.append(f"{label} permission_policy.tier_classes[{tier!r}] has invalid class {cls!r}")
            continue
        tier_classes[tier] = cls

    full_access_tiers = _validate_unique_str_list(
        f"{label} permission_policy.full_access_tiers",
        policy.get("full_access_tiers", []),
        errors,
    ) or []
    for tier in full_access_tiers:
        if tier not in tier_classes:
            errors.append(f"{label} full_access_tiers references undeclared tier {tier!r}")
        elif tier_classes[tier] != "full":
            errors.append(f"{label} full_access_tiers tier {tier!r} must have class 'full'")

    full_access_options = policy.get("full_access_options", [])
    option_ids: set[str] = set()
    if not isinstance(full_access_options, list):
        errors.append(f"{label} permission_policy.full_access_options must be an array")
    else:
        for idx, opt in enumerate(full_access_options):
            if not isinstance(opt, dict):
                errors.append(f"{label} full_access_options[{idx}] must be an object")
                continue
            opt_id = opt.get("option_id")
            values = _validate_unique_str_list(
                f"{label} full_access_options[{idx}].values",
                opt.get("values"),
                errors,
            ) or []
            if not isinstance(opt_id, str) or not opt_id.strip():
                errors.append(f"{label} full_access_options[{idx}].option_id must be non-empty")
            else:
                option_ids.add(opt_id)
            if not values:
                errors.append(f"{label} full_access_options[{idx}].values must not be empty")

    for tier, cls in tier_classes.items():
        if cls == "full" and tier not in full_access_tiers and tier not in option_ids:
            errors.append(f"{label} full-class tier {tier!r} must be listed in full_access_tiers or full_access_options")

    read_only_tiers = _validate_unique_str_list(
        f"{label} permission_policy.read_only_tiers",
        policy.get("read_only_tiers", []),
        errors,
    ) or []
    for tier in read_only_tiers:
        if tier not in tier_classes:
            errors.append(f"{label} read_only_tiers references undeclared tier {tier!r}")
        elif tier_classes[tier] == "full" or tier in full_access_tiers:
            errors.append(f"{label} read_only_tiers tier {tier!r} must not be full access")

    for optional_list_field in ("disabled_tiers", "untested_tiers"):
        if optional_list_field in policy:
            items = _validate_unique_str_list(
                f"{label} permission_policy.{optional_list_field}",
                policy[optional_list_field],
                errors,
            ) or []
            for tier in items:
                if tier not in tier_classes:
                    errors.append(f"{label} {optional_list_field} references undeclared tier {tier!r}")

    confirm_class = policy.get("default_confirm_class")
    if confirm_class not in ALLOWED_CONFIRM_CLASSES:
        errors.append(f"{label} permission_policy.default_confirm_class invalid: {confirm_class!r}")
    exec_signal = policy.get("unapproved_exec_signal")
    if not isinstance(exec_signal, str) or not exec_signal.strip():
        errors.append(f"{label} permission_policy.unapproved_exec_signal must be a non-empty string")

    fallback_tiers = capabilities.get("fallback_permission_tiers")
    fallback_list: list[str] | None = None
    if fallback_tiers is not None:
        fallback_list = _validate_unique_str_list(
            f"{label} capabilities.fallback_permission_tiers",
            fallback_tiers,
            errors,
        )
        if not fallback_list:
            errors.append(f"{label} capabilities.fallback_permission_tiers must not be empty")
        else:
            for tier in fallback_list:
                if tier not in tier_classes:
                    errors.append(f"{label} fallback_permission_tiers references undeclared tier {tier!r}")

    perm_default = capabilities.get("permission_default")
    if perm_default is not None:
        if not isinstance(perm_default, str) or not perm_default.strip():
            errors.append(f"{label} capabilities.permission_default must be a non-empty string")
        elif perm_default not in tier_classes:
            errors.append(f"{label} capabilities.permission_default {perm_default!r} not in tier_classes")
        else:
            if tier_classes[perm_default] == "full" or perm_default in full_access_tiers:
                errors.append(f"{label} capabilities.permission_default must not default to full access tier {perm_default!r}")
            if fallback_list is not None and perm_default not in fallback_list:
                errors.append(f"{label} capabilities.permission_default {perm_default!r} missing from fallback_permission_tiers")

    return tier_classes


def _validate_capabilities(label: str, agent_manifest: dict, errors: list[str]) -> dict:
    capabilities = agent_manifest.get("capabilities")
    if not isinstance(capabilities, dict) or not capabilities:
        errors.append(f"{label} agent-manifest capabilities must be a non-empty object")
        return {}
    if capabilities.get("allow_unadvertised_acp_mode") is not False:
        errors.append(f"{label} capabilities.allow_unadvertised_acp_mode must be explicitly false")
    for key, val in capabilities.items():
        if key in ALLOWED_BOOL_CAPABILITIES:
            if not isinstance(val, bool):
                errors.append(f"{label} capabilities.{key} must be a boolean")
        elif key in ENUM_CAPABILITIES:
            if not isinstance(val, str) or val not in ENUM_CAPABILITIES[key]:
                errors.append(f"{label} capabilities.{key} has unsupported value {val!r}")
        elif key == "subtask_stop":
            _validate_unique_str_list(f"{label} capabilities.subtask_stop", val, errors)
        elif key == "image_limits":
            if not isinstance(val, dict):
                errors.append(f"{label} capabilities.image_limits must be an object")
            else:
                for lim_key in ("max_images_per_turn", "max_bytes"):
                    lim_val = val.get(lim_key)
                    if isinstance(lim_val, bool) or not isinstance(lim_val, int) or lim_val <= 0:
                        errors.append(f"{label} capabilities.image_limits.{lim_key} must be a positive integer")
        elif key in ("fallback_permission_tiers", "permission_default"):
            continue
        else:
            errors.append(f"{label} capabilities declares unknown key {key!r}")
    return capabilities


def validate_agent_manifest(
    label: str,
    plugin_dir: Path,
    agent_id: str,
    contrib: dict,
    agent_manifest: dict,
) -> list[str]:
    """Validate ACP agent-manifest contract: launch, permission_mode_args, probe, auth, policy."""
    errors: list[str] = []

    manifest_rel = contrib.get("manifest_path")
    expected_rel = f"agents/{agent_id}/agent-manifest.json"
    if manifest_rel != expected_rel:
        errors.append(f"{label} manifest_path must be {expected_rel!r}, got {manifest_rel!r}")
    target = _validate_safe_rel_path(
        f"{label} manifest_path",
        plugin_dir,
        manifest_rel,
        expected_suffix=".json",
        errors=errors,
    )
    expected_sha = contrib.get("manifest_sha256")
    if not isinstance(expected_sha, str) or not SHA256_HEX_PATTERN.fullmatch(expected_sha):
        errors.append(f"{label} manifest_sha256 must be 64 lowercase hex characters")
    elif target is not None:
        actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_sha != expected_sha:
            errors.append(f"{label} manifest_sha256 mismatch: expected {expected_sha}, got {actual_sha}")

    if agent_manifest.get("schema") != "soiadeck.agent-manifest/v1":
        errors.append(f"{label} agent-manifest schema must be 'soiadeck.agent-manifest/v1'")
    if agent_manifest.get("agent_id") != agent_id:
        errors.append(f"{label} agent-manifest agent_id mismatch: {agent_manifest.get('agent_id')!r}")
    if agent_manifest.get("driver") != "acp":
        errors.append(f"{label} agent-manifest driver must be 'acp'")
    if agent_manifest.get("channel") != "acp":
        errors.append(f"{label} agent-manifest channel must be 'acp'")
    if not isinstance(agent_manifest.get("display_name"), str) or not agent_manifest["display_name"].strip():
        errors.append(f"{label} agent-manifest display_name must be a non-empty string")
    if not isinstance(agent_manifest.get("visible"), bool):
        errors.append(f"{label} agent-manifest visible must be a boolean")
    for str_field in ("support_level", "distribution", "integration_kind"):
        val = agent_manifest.get(str_field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"{label} agent-manifest {str_field} must be a non-empty string")

    min_ver = agent_manifest.get("min_version")
    if not isinstance(min_ver, str) or not SAFE_VERSION_PATTERN.fullmatch(min_ver):
        errors.append(f"{label} agent-manifest min_version is invalid: {min_ver!r}")
    verified_versions = agent_manifest.get("verified_versions")
    if not isinstance(verified_versions, list):
        errors.append(f"{label} agent-manifest verified_versions must be an array")
    else:
        seen_vers: set[str] = set()
        for ver in verified_versions:
            if not isinstance(ver, str) or not SAFE_VERSION_PATTERN.fullmatch(ver):
                errors.append(f"{label} agent-manifest verified_versions contains invalid version {ver!r}")
            elif ver in seen_vers:
                errors.append(f"{label} agent-manifest verified_versions contains duplicate {ver!r}")
            else:
                seen_vers.add(ver)

    if agent_manifest.get("resources") not in (None, []):
        errors.append(f"{label} agent-manifest resources must be empty for declarative ACP plugins")

    host_identity = agent_manifest.get("host_identity")
    expected_cmd: str | None = None
    if not isinstance(host_identity, dict):
        errors.append(f"{label} agent-manifest host_identity must be an object")
    else:
        cmd = host_identity.get("command")
        if not isinstance(cmd, str) or not BARE_COMMAND_PATTERN.fullmatch(cmd):
            errors.append(f"{label} host_identity.command must be a bare executable name, got {cmd!r}")
        else:
            expected_cmd = cmd
        if "version_args" in host_identity:
            ver_args = host_identity["version_args"]
            if not isinstance(ver_args, list) or not ver_args:
                errors.append(f"{label} host_identity.version_args must be a non-empty array")
            else:
                for idx, tok in enumerate(ver_args):
                    _validate_safe_arg_token(f"{label} host_identity.version_args[{idx}]", tok, errors)

    capabilities = _validate_capabilities(label, agent_manifest, errors)
    tier_classes = _validate_permission_policy(label, agent_manifest.get("permission_policy"), capabilities, errors)
    full_access_tiers = set(
        agent_manifest.get("permission_policy", {}).get("full_access_tiers", [])
        if isinstance(agent_manifest.get("permission_policy"), dict)
        and isinstance(agent_manifest.get("permission_policy", {}).get("full_access_tiers", []), list)
        else []
    )

    launch = agent_manifest.get("launch")
    launch_argv: list[str] | None = None
    if not isinstance(launch, dict):
        errors.append(f"{label} agent-manifest launch must be an object")
    else:
        launch_argv = _validate_argv_list(f"{label} launch.argv", launch.get("argv"), expected_cmd, errors)
        if launch_argv is not None:
            for token in launch_argv[1:]:
                if token in FORBIDDEN_LAUNCH_FLAGS:
                    errors.append(f"{label} launch.argv contains forbidden privilege flag {token!r}")
        if launch.get("cwd") != "session_working_directory":
            errors.append(f"{label} launch.cwd must be 'session_working_directory', got {launch.get('cwd')!r}")
        if "env_isolation" in launch:
            env_iso = launch["env_isolation"]
            if not isinstance(env_iso, dict):
                errors.append(f"{label} launch.env_isolation must be an object")
            elif "home_env" in env_iso:
                home_env = env_iso["home_env"]
                if not isinstance(home_env, str) or not ENV_VAR_NAME_PATTERN.fullmatch(home_env):
                    errors.append(f"{label} launch.env_isolation.home_env is invalid: {home_env!r}")
                elif home_env.startswith("SOIADECK_"):
                    errors.append(f"{label} launch.env_isolation.home_env must not use SOIADECK_ prefix: {home_env!r}")

        if "permission_mode_args" in launch:
            mode_args = launch["permission_mode_args"]
            if not isinstance(mode_args, dict) or not mode_args:
                errors.append(f"{label} launch.permission_mode_args must be a non-empty object")
            else:
                for mode_key, arg_list in mode_args.items():
                    if not isinstance(mode_key, str) or not MODE_KEY_PATTERN.fullmatch(mode_key):
                        errors.append(f"{label} launch.permission_mode_args has invalid key {mode_key!r}")
                        continue
                    if mode_key not in tier_classes:
                        errors.append(f"{label} launch.permission_mode_args[{mode_key!r}] not declared in permission_policy.tier_classes")
                    elif tier_classes[mode_key] == "full" and mode_key not in full_access_tiers:
                        errors.append(f"{label} launch.permission_mode_args[{mode_key!r}] full tier missing from full_access_tiers")
                    if not isinstance(arg_list, list) or not arg_list:
                        errors.append(f"{label} launch.permission_mode_args[{mode_key!r}] must be a non-empty array")
                        continue
                    for idx, tok in enumerate(arg_list):
                        _validate_safe_arg_token(f"{label} launch.permission_mode_args[{mode_key!r}][{idx}]", tok, errors)
                    if isinstance(arg_list[0], str) and not arg_list[0].startswith("-"):
                        errors.append(
                            f"{label} launch.permission_mode_args[{mode_key!r}][0] must be a CLI flag starting with '-', got {arg_list[0]!r}"
                        )

    probe = agent_manifest.get("probe")
    if not isinstance(probe, dict):
        errors.append(f"{label} agent-manifest probe must be an object")
    else:
        if probe.get("writes_disk") is not False:
            errors.append(f"{label} probe.writes_disk must be explicitly false")
        version_argv = _validate_argv_list(f"{label} probe.version_argv", probe.get("version_argv"), expected_cmd, errors)
        help_argv = _validate_argv_list(f"{label} probe.help_argv", probe.get("help_argv"), expected_cmd, errors)
        req_tokens = probe.get("required_help_tokens")
        if not isinstance(req_tokens, list):
            errors.append(f"{label} probe.required_help_tokens must be an array")
        else:
            for idx, tok in enumerate(req_tokens):
                _validate_safe_arg_token(f"{label} probe.required_help_tokens[{idx}]", tok, errors)
        forbidden_tokens = probe.get("forbidden_argv_tokens")
        if not isinstance(forbidden_tokens, list):
            errors.append(f"{label} probe.forbidden_argv_tokens must be an array")
        else:
            forbidden_set: set[str] = set()
            for idx, tok in enumerate(forbidden_tokens):
                if not isinstance(tok, str) or not tok.strip():
                    errors.append(f"{label} probe.forbidden_argv_tokens[{idx}] must be a non-empty string")
                else:
                    forbidden_set.add(tok)
            for argv_name, argv_val in (("probe.version_argv", version_argv), ("probe.help_argv", help_argv)):
                if argv_val is not None:
                    for tok in argv_val[1:]:
                        if tok in forbidden_set:
                            errors.append(f"{label} {argv_name} contains forbidden token {tok!r}")
            # Bare subcommands such as "acp" are forbidden only during read-only probing; flags apply to launch too.
            if launch_argv is not None:
                for tok in launch_argv[1:]:
                    if tok.startswith("-") and tok in forbidden_set:
                        errors.append(f"{label} launch.argv contains forbidden flag {tok!r}")

    auth = agent_manifest.get("auth")
    login_command = agent_manifest.get("login_command")
    if not isinstance(auth, dict):
        errors.append(f"{label} agent-manifest auth must be an object")
    else:
        auth_mode = auth.get("mode")
        if auth_mode not in ALLOWED_AUTH_MODES:
            errors.append(f"{label} auth.mode has unsupported value {auth_mode!r}")
        if auth.get("status_argv") is not None:
            _validate_argv_list(f"{label} auth.status_argv", auth.get("status_argv"), expected_cmd, errors)
        login_argv = auth.get("login_argv")
        if login_argv is not None:
            _validate_argv_list(f"{label} auth.login_argv", login_argv, expected_cmd, errors)
        if login_command is not None:
            _validate_argv_list(f"{label} login_command", login_command, expected_cmd, errors)
        if login_argv != login_command:
            errors.append(f"{label} auth.login_argv must match login_command")
        if auth_mode == "interactive_only" and (login_argv is not None or login_command is not None):
            errors.append(f"{label} interactive_only auth must not declare login_argv or login_command")
        if "credentials_missing_markers" in auth:
            markers = _validate_unique_str_list(
                f"{label} auth.credentials_missing_markers",
                auth["credentials_missing_markers"],
                errors,
            )
            if not markers:
                errors.append(f"{label} auth.credentials_missing_markers must not be empty")

    if "tool_map" in agent_manifest:
        tool_map = agent_manifest["tool_map"]
        if not isinstance(tool_map, dict):
            errors.append(f"{label} tool_map must be an object")
        else:
            for tool_name, entry in tool_map.items():
                if not isinstance(entry, dict) or not isinstance(entry.get("kind"), str) or not entry["kind"].strip():
                    errors.append(f"{label} tool_map[{tool_name!r}] must declare a non-empty 'kind'")

    _check_text_hygiene(
        f"{label} agent-manifest",
        json.dumps(agent_manifest, ensure_ascii=False),
        errors,
        check_placeholders=False,
    )
    return errors


def validate_acp_plugin_boundary(
    label: str,
    plugin_dir: Path,
    agent_id: str,
    plugin_manifest: dict,
) -> list[str]:
    """Validate declarative Manifest v2 constraints and zero-code directory layout."""
    errors: list[str] = []
    plugin_id = f"soiadeck-acp-{agent_id}-agent"

    if plugin_manifest.get("plugin_id") != plugin_id:
        errors.append(f"{label} plugin_id must be {plugin_id!r}, got {plugin_manifest.get('plugin_id')!r}")
    if plugin_manifest.get("category") != "agents":
        errors.append(f"{label} category must be 'agents', got {plugin_manifest.get('category')!r}")
    if plugin_manifest.get("runtime") != "none":
        errors.append(f"{label} runtime must be 'none', got {plugin_manifest.get('runtime')!r}")
    if plugin_manifest.get("kind") != "product":
        errors.append(f"{label} kind must be 'product', got {plugin_manifest.get('kind')!r}")
    if plugin_manifest.get("trust_tier") != "verified-market":
        errors.append(f"{label} trust_tier must be 'verified-market', got {plugin_manifest.get('trust_tier')!r}")

    for forbidden_key in FORBIDDEN_TOP_LEVEL_MANIFEST_KEYS:
        if forbidden_key in plugin_manifest:
            errors.append(f"{label} must not declare forbidden top-level key {forbidden_key!r}")

    entrypoints = plugin_manifest.get("entrypoints")
    if entrypoints != {"backend": "", "web": ""}:
        errors.append(f"{label} entrypoints must have empty backend and web, got {entrypoints!r}")

    for empty_list_key in (
        "dependencies",
        "optional_capabilities",
        "provides_capabilities",
        "required_platform_capabilities",
        "requires",
        "provides",
        "interfaces",
        "children",
    ):
        if plugin_manifest.get(empty_list_key) != []:
            errors.append(f"{label} {empty_list_key} must be empty for declarative ACP plugins")

    settings_schema = plugin_manifest.get("settings_schema")
    if (
        not isinstance(settings_schema, dict)
        or settings_schema.get("type") != "object"
        or settings_schema.get("properties") != {}
        or settings_schema.get("additionalProperties") is not False
    ):
        errors.append(f"{label} settings_schema must be a closed empty object schema")

    storage = plugin_manifest.get("storage")
    if not isinstance(storage, dict):
        errors.append(f"{label} storage must be an object")
    else:
        if storage.get("namespace") != plugin_id:
            errors.append(f"{label} storage.namespace must equal {plugin_id!r}")
        if storage.get("blob_classes") != []:
            errors.append(f"{label} storage.blob_classes must be empty")
        if storage.get("databases"):
            errors.append(f"{label} storage.databases must be empty or absent")

    contributions = plugin_manifest.get("contributions")
    if not isinstance(contributions, list) or len(contributions) != 1 or not isinstance(contributions[0], dict):
        errors.append(f"{label} contributions must contain exactly 1 acp_agent_adapter entry")
    else:
        contrib = contributions[0]
        if contrib.get("contribution_type") != "acp_agent_adapter":
            errors.append(f"{label} contribution_type must be 'acp_agent_adapter'")
        if contrib.get("agent_id") != agent_id:
            errors.append(f"{label} contribution agent_id must be {agent_id!r}")
        if contrib.get("contribution_id") != f"{plugin_id}.acp.{agent_id}":
            errors.append(f"{label} contribution_id must be '{plugin_id}.acp.{agent_id}'")
        if contrib.get("resource_id") != f"{plugin_id}.{agent_id}":
            errors.append(f"{label} resource_id must be '{plugin_id}.{agent_id}'")

    expected_files = {
        "README.md",
        "soiadeck-plugin.json",
        "release-metadata.json",
        f"agents/{agent_id}/agent-manifest.json",
        f"assets/{agent_id}-icon.svg",
        *(f"locales/{loc}.json" for loc in FIVE_LOCALES),
    }
    actual_files: set[str] = set()
    for path in sorted(plugin_dir.rglob("*")):
        rel = path.relative_to(plugin_dir)
        if path.is_dir():
            if path.name in FORBIDDEN_PLUGIN_DIR_NAMES:
                errors.append(f"{label} contains forbidden directory {rel.as_posix()!r}")
            continue
        actual_files.add(rel.as_posix())
        if path.suffix.lower() not in ALLOWED_PLUGIN_FILE_EXTENSIONS:
            errors.append(f"{label} contains forbidden non-declarative file {rel.as_posix()!r}")
        if path.name == "ipc_worker.py":
            errors.append(f"{label} contains deprecated ipc_worker.py")

    missing = sorted(expected_files - actual_files)
    extra = sorted(actual_files - expected_files)
    if missing:
        errors.append(f"{label} missing required files: {missing!r}")
    if extra:
        errors.append(f"{label} contains unexpected files: {extra!r}")

    _check_text_hygiene(
        f"{label} plugin-manifest",
        json.dumps(plugin_manifest, ensure_ascii=False),
        errors,
        check_placeholders=False,
    )
    return errors


def _validate_localized_script(label: str, locale: str, text: str, errors: list[str]) -> None:
    if locale in ("zh-CN", "zh-TW") and not CJK_PATTERN.search(text):
        errors.append(f"{label} ({locale}) must contain CJK characters")
    elif locale == "ja-JP" and not KANA_PATTERN.search(text):
        errors.append(f"{label} (ja-JP) must contain Japanese kana characters")
    elif locale in ("en-US", "de-DE"):
        if not LATIN_PATTERN.search(text):
            errors.append(f"{label} ({locale}) must contain Latin characters")
        if CJK_PATTERN.search(text):
            errors.append(f"{label} ({locale}) must not contain CJK characters")


def validate_acp_locales(
    label: str,
    plugin_dir: Path,
    plugin_manifest: dict,
) -> list[str]:
    """Validate strict five-locale symmetry, placeholders, keys, and script sanity."""
    errors: list[str] = []
    display_name_key = plugin_manifest.get("display_name_key")
    description_key = plugin_manifest.get("description_key")
    if not isinstance(display_name_key, str) or not display_name_key.strip():
        errors.append(f"{label} display_name_key must be a non-empty string")
        return errors
    if not isinstance(description_key, str) or not description_key.strip():
        errors.append(f"{label} description_key must be a non-empty string")
        return errors
    expected_keys = {display_name_key, description_key}

    locales_cfg = plugin_manifest.get("locales")
    if not isinstance(locales_cfg, dict):
        errors.append(f"{label} missing locales configuration")
    else:
        if locales_cfg.get("default_locale") not in FIVE_LOCALES:
            errors.append(f"{label} invalid default_locale: {locales_cfg.get('default_locale')!r}")
        supported = locales_cfg.get("supported_locales")
        if supported != list(FIVE_LOCALES):
            errors.append(f"{label} supported_locales must equal {list(FIVE_LOCALES)!r}, got {supported!r}")
        resources = locales_cfg.get("resources")
        expected_resources = {loc: f"locales/{loc}.json" for loc in FIVE_LOCALES}
        if resources != expected_resources:
            errors.append(f"{label} locales.resources mismatch: {resources!r}")

    locales_dir = plugin_dir / "locales"
    expected_locale_files = sorted(f"{loc}.json" for loc in FIVE_LOCALES)
    if not locales_dir.is_dir():
        errors.append(f"{label} missing locales/ directory")
        return errors
    actual_locale_files = sorted(p.name for p in locales_dir.iterdir() if p.is_file())
    if actual_locale_files != expected_locale_files:
        errors.append(f"{label} locales/ files must be exactly {expected_locale_files!r}, got {actual_locale_files!r}")

    locale_docs: dict[str, dict] = {}
    title_placeholders: dict[str, set[str]] = {}
    desc_placeholders: dict[str, set[str]] = {}
    for loc in FIVE_LOCALES:
        loc_path = locales_dir / f"{loc}.json"
        if not loc_path.is_file():
            errors.append(f"{label} missing locales/{loc}.json")
            continue
        try:
            doc = _load_json(loc_path)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            errors.append(f"{label} invalid locales/{loc}.json: {exc}")
            continue
        locale_docs[loc] = doc
        if set(doc.keys()) != expected_keys:
            errors.append(f"{label} locales/{loc}.json keys must be {sorted(expected_keys)!r}, got {sorted(doc.keys())!r}")
        for key_name, holder in ((display_name_key, title_placeholders), (description_key, desc_placeholders)):
            val = doc.get(key_name)
            if not isinstance(val, str) or not val.strip():
                errors.append(f"{label} locales/{loc}.json[{key_name!r}] must be a non-empty string")
                continue
            if val.strip() == key_name:
                errors.append(f"{label} locales/{loc}.json[{key_name!r}] leaks raw message key")
            _check_text_hygiene(f"{label} locales/{loc}.json[{key_name}]", val, errors)
            holder[loc] = set(FORMAT_TOKEN_PATTERN.findall(val))
            if key_name == description_key:
                _validate_localized_script(f"{label} locales/{loc}.json[{description_key}]", loc, val, errors)

    for holder_label, holder in (("locale title", title_placeholders), ("locale description", desc_placeholders)):
        if len(holder) == len(FIVE_LOCALES):
            baseline = holder[FIVE_LOCALES[0]]
            for loc in FIVE_LOCALES[1:]:
                if holder[loc] != baseline:
                    errors.append(
                        f"{label} {holder_label} placeholder drift in {loc}: {sorted(holder[loc])} != {sorted(baseline)}"
                    )

    for field, max_len in (("display_name", MAX_DISPLAY_NAME_LEN), ("summary", MAX_SUMMARY_LEN)):
        mapping = plugin_manifest.get(field)
        if not isinstance(mapping, dict):
            errors.append(f"{label} {field} must be an object")
            continue
        if set(mapping.keys()) != set(FIVE_LOCALES):
            errors.append(f"{label} {field} must declare exact 5 locales, got {sorted(mapping.keys())!r}")
        field_placeholders: dict[str, set[str]] = {}
        for loc in FIVE_LOCALES:
            text = mapping.get(loc)
            if not isinstance(text, str) or not text.strip():
                errors.append(f"{label} {field}[{loc!r}] must be a non-empty string")
                continue
            if len(text) > max_len:
                errors.append(f"{label} {field}[{loc!r}] exceeds max length {max_len}")
            if text.strip() in expected_keys:
                errors.append(f"{label} {field}[{loc!r}] leaks raw message key")
            _check_text_hygiene(f"{label} {field}[{loc}]", text, errors)
            field_placeholders[loc] = set(FORMAT_TOKEN_PATTERN.findall(text))
            if field == "display_name" and loc in locale_docs:
                if locale_docs[loc].get(display_name_key) != text:
                    errors.append(f"{label} display_name[{loc}] differs from locales/{loc}.json[{display_name_key}]")
            if field == "summary":
                _validate_localized_script(f"{label} summary[{loc}]", loc, text, errors)

        if len(field_placeholders) == len(FIVE_LOCALES):
            baseline = field_placeholders[FIVE_LOCALES[0]]
            for loc in FIVE_LOCALES[1:]:
                if field_placeholders[loc] != baseline:
                    errors.append(
                        f"{label} {field} placeholder drift in {loc}: {sorted(field_placeholders[loc])} != {sorted(baseline)}"
                    )
        if field == "summary" and set(mapping.keys()) == set(FIVE_LOCALES):
            if mapping["zh-CN"] == mapping["zh-TW"]:
                errors.append(f"{label} summary[zh-CN] and summary[zh-TW] must not be identical copies")
            if mapping["en-US"] == mapping["de-DE"]:
                errors.append(f"{label} summary[en-US] and summary[de-DE] must not be identical copies")

    return errors


def validate_acp_plugin_contract(plugin_dir: Path) -> list[str]:
    """Run the full ACP contract suite against one plugin directory."""
    errors: list[str] = []
    match = ACP_PLUGIN_DIR_PATTERN.fullmatch(plugin_dir.name)
    if not match:
        return [f"plugins/{plugin_dir.name} does not match soiadeck-acp-<agent>-agent naming"]
    agent_id = match.group(1)
    label = f"plugins/{plugin_dir.name}"

    manifest_path = plugin_dir / "soiadeck-plugin.json"
    if not manifest_path.is_file():
        return [f"{label} missing soiadeck-plugin.json"]
    plugin_manifest = _load_json(manifest_path)

    errors.extend(validate_acp_plugin_boundary(label, plugin_dir, agent_id, plugin_manifest))
    errors.extend(validate_acp_locales(label, plugin_dir, plugin_manifest))

    contributions = plugin_manifest.get("contributions", [])
    if isinstance(contributions, list) and len(contributions) == 1 and isinstance(contributions[0], dict):
        contrib = contributions[0]
        errors.extend(validate_acp_icon(label, plugin_dir, agent_id, contrib))
        agent_manifest_path = plugin_dir / f"agents/{agent_id}/agent-manifest.json"
        if agent_manifest_path.is_file():
            agent_manifest = _load_json(agent_manifest_path)
            errors.extend(validate_agent_manifest(label, plugin_dir, agent_id, contrib, agent_manifest))
    return errors


def _write_synthetic_acp_plugin(
    root: Path,
    agent_id: str = "demo",
    *,
    svg_text: str = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="7" fill="#0891B2"/>'
        '<circle cx="16" cy="16" r="6" fill="#FFFFFF"/></svg>'
    ),
    agent_manifest_overrides: dict | None = None,
    plugin_manifest_overrides: dict | None = None,
    locale_overrides: dict[str, dict] | None = None,
    omit_locale: str | None = None,
    extra_files: dict[str, str] | None = None,
) -> Path:
    plugin_id = f"soiadeck-acp-{agent_id}-agent"
    plugin_dir = root / "plugins" / plugin_id
    (plugin_dir / "agents" / agent_id).mkdir(parents=True)
    (plugin_dir / "assets").mkdir(parents=True)
    (plugin_dir / "locales").mkdir(parents=True)

    icon_rel = f"assets/{agent_id}-icon.svg"
    icon_path = plugin_dir / icon_rel
    icon_path.write_text(svg_text, encoding="utf-8")
    icon_sha = hashlib.sha256(icon_path.read_bytes()).hexdigest()

    agent_manifest: dict = {
        "schema": "soiadeck.agent-manifest/v1",
        "agent_id": agent_id,
        "display_name": "Demo Agent",
        "driver": "acp",
        "channel": "acp",
        "integration_kind": "subscription_cli",
        "support_level": "experimental",
        "visible": True,
        "distribution": "binary",
        "min_version": "1.0.0",
        "verified_versions": ["1.0.0"],
        "login_command": ["demo", "auth", "login"],
        "host_identity": {"command": "demo", "version_args": ["--version"]},
        "probe": {
            "version_argv": ["demo", "--version"],
            "help_argv": ["demo", "--help"],
            "required_help_tokens": ["--mode", "acp"],
            "forbidden_argv_tokens": ["--yolo", "acp"],
            "writes_disk": False,
        },
        "launch": {
            "argv": ["demo", "--mode", "acp"],
            "permission_mode_args": {"bypass": ["--permission-mode", "bypass"]},
            "cwd": "session_working_directory",
            "env_isolation": {"home_env": "DEMO_HOME"},
        },
        "auth": {
            "mode": "provider_keys",
            "status_argv": ["demo", "auth", "status"],
            "login_argv": ["demo", "auth", "login"],
            "credentials_missing_markers": ["login_required"],
        },
        "resources": [],
        "capabilities": {
            "list_models": True,
            "plan": True,
            "session_permission_change": True,
            "allow_unadvertised_acp_mode": False,
            "permission_default": "default",
            "fallback_permission_tiers": ["default", "plan", "bypass"],
        },
        "permission_policy": {
            "tier_classes": {"default": "ask", "plan": "ask", "bypass": "full"},
            "full_access_tiers": ["bypass"],
            "read_only_tiers": ["plan"],
            "default_confirm_class": "none",
            "unapproved_exec_signal": "tool_result_without_approval",
        },
    }
    if agent_manifest_overrides:
        agent_manifest.update(copy.deepcopy(agent_manifest_overrides))

    agent_manifest_rel = f"agents/{agent_id}/agent-manifest.json"
    agent_manifest_path = plugin_dir / agent_manifest_rel
    agent_manifest_path.write_text(json.dumps(agent_manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    agent_manifest_sha = hashlib.sha256(agent_manifest_path.read_bytes()).hexdigest()

    display_name = {
        "zh-CN": "Demo ACP 适配器",
        "zh-TW": "Demo ACP 轉接器",
        "en-US": "Demo ACP Adapter",
        "ja-JP": "Demo ACP アダプター",
        "de-DE": "Demo ACP-Adapter",
    }
    summary = {
        "zh-CN": "通过声明式 ACP 清单接入 Demo。",
        "zh-TW": "透過宣告式 ACP 清單接入 Demo。",
        "en-US": "Declarative ACP adapter connecting Demo.",
        "ja-JP": "宣言型 ACP マニフェストで Demo に接続します。",
        "de-DE": "Deklarativer ACP-Adapter für Demo.",
    }
    title_key = f"plugins.agent_{agent_id}.title"
    desc_key = f"plugins.agent_{agent_id}.description"

    for loc in FIVE_LOCALES:
        if loc == omit_locale:
            continue
        doc = {title_key: display_name[loc], desc_key: summary[loc]}
        if locale_overrides and loc in locale_overrides:
            doc = copy.deepcopy(locale_overrides[loc])
        (plugin_dir / "locales" / f"{loc}.json").write_text(
            json.dumps(doc, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    plugin_manifest: dict = {
        "schema": "soiadeck.plugin-manifest/v2",
        "plugin_id": plugin_id,
        "kind": "product",
        "version": "0.1.0",
        "api_version": "soiadeck.plugin/v2",
        "host_api": ">=0.18.0 <1.0.0",
        "display_name_key": title_key,
        "description_key": desc_key,
        "category": "agents",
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
        "settings_schema": {"type": "object", "additionalProperties": False, "properties": {}},
        "entrypoints": {"backend": "", "web": ""},
        "children": [],
        "contributions": [
            {
                "contribution_id": f"{plugin_id}.acp.{agent_id}",
                "contribution_type": "acp_agent_adapter",
                "resource_id": f"{plugin_id}.{agent_id}",
                "agent_id": agent_id,
                "manifest_path": agent_manifest_rel,
                "manifest_sha256": agent_manifest_sha,
                "icon_path": icon_rel,
                "icon_sha256": icon_sha,
            }
        ],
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
    if plugin_manifest_overrides:
        plugin_manifest.update(copy.deepcopy(plugin_manifest_overrides))

    (plugin_dir / "soiadeck-plugin.json").write_text(
        json.dumps(plugin_manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (plugin_dir / "README.md").write_text(f"# {plugin_id}\n", encoding="utf-8")
    (plugin_dir / "release-metadata.json").write_text(
        json.dumps({"versions": [{"version": "0.1.0", "host_api": ">=0.18.0 <1.0.0"}]}, indent=2),
        encoding="utf-8",
    )

    if extra_files:
        for rel_path, content in extra_files.items():
            file_path = plugin_dir / rel_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")

    return plugin_dir


class OfficialAcpAgentsContractTest(unittest.TestCase):
    def test_auto_discovery_matches_exact_10_official_acp_agents(self) -> None:
        discovered = discover_acp_agent_dirs(PLUGINS_DIR)
        discovered_ids = [path.name for path in discovered]
        self.assertEqual(len(discovered_ids), 10)
        self.assertEqual(discovered_ids, list(EXPECTED_ACP_PLUGIN_IDS))

    def test_all_10_acp_agents_pass_full_contract(self) -> None:
        discovered = discover_acp_agent_dirs(PLUGINS_DIR)
        self.assertEqual(len(discovered), 10)
        for plugin_dir in discovered:
            with self.subTest(plugin_id=plugin_dir.name):
                errors = validate_acp_plugin_contract(plugin_dir)
                self.assertEqual(errors, [], f"Contract errors for {plugin_dir.name}: {errors}")

    def test_all_10_acp_agents_align_with_registry_and_release_metadata(self) -> None:
        registry = _load_json(REGISTRY_PATH)
        reg_by_id = {entry["plugin_id"]: entry for entry in registry["plugins"]}
        for plugin_dir in discover_acp_agent_dirs(PLUGINS_DIR):
            with self.subTest(plugin_id=plugin_dir.name):
                manifest = _load_json(plugin_dir / "soiadeck-plugin.json")
                release_meta = _load_json(plugin_dir / "release-metadata.json")
                entry = reg_by_id.get(plugin_dir.name)
                self.assertIsNotNone(entry, f"{plugin_dir.name} missing from registry.json")
                assert isinstance(entry, dict)
                self.assertEqual(entry.get("category"), "agents")
                self.assertEqual(entry.get("runtime"), "none")
                # The source may be ahead of the market until the next signing.
                latest = str(entry.get("latest_version"))
                self.assertLessEqual(_version_key(latest), _version_key(manifest["version"]))
                self.assertEqual(entry.get("display_name"), manifest["display_name"])
                self.assertEqual(entry.get("summary"), manifest["summary"])

                versions = release_meta.get("versions")
                self.assertIsInstance(versions, list)
                assert isinstance(versions, list)
                self.assertTrue(versions)
                matching = [v for v in versions if isinstance(v, dict) and v.get("version") == latest]
                self.assertEqual(len(matching), 1)
                self.assertEqual(matching[0].get("host_api"), manifest["host_api"])
                hygiene_errors: list[str] = []
                _check_text_hygiene(
                    f"plugins/{plugin_dir.name}/release-metadata.json",
                    json.dumps(release_meta, ensure_ascii=False),
                    hygiene_errors,
                    check_placeholders=False,
                )
                self.assertEqual(hygiene_errors, [])

    def test_negative_launch_and_permission_mode_args_interception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            baseline = _write_synthetic_acp_plugin(root / "ok")
            self.assertEqual(validate_acp_plugin_contract(baseline), [])

            cases = (
                (
                    "shell-injection",
                    {"launch": {"argv": ["demo", "--mode;rm"], "cwd": "session_working_directory"}},
                    "unsafe shell",
                ),
                (
                    "command-sub-injection",
                    {"launch": {"argv": ["demo", "$(id)"], "cwd": "session_working_directory"}},
                    "unsafe shell",
                ),
                (
                    "absolute-launch-path",
                    {"launch": {"argv": ["/opt/bin/demo", "--mode", "acp"], "cwd": "session_working_directory"}},
                    "absolute or backslash path",
                ),
                (
                    "local-path-in-launch",
                    {
                        "launch": {
                            "argv": ["demo", "/Us" + "ers/dev/bin/demo"],
                            "cwd": "session_working_directory",
                        }
                    },
                    "absolute or backslash path",
                ),
                (
                    "argv0-mismatch",
                    {"launch": {"argv": ["other-cli", "--mode", "acp"], "cwd": "session_working_directory"}},
                    "must match host_identity.command",
                ),
                (
                    "hardcoded-bypass-flag",
                    {"launch": {"argv": ["demo", "--yolo"], "cwd": "session_working_directory"}},
                    "forbidden privilege flag",
                ),
                (
                    "hardcoded-cwd",
                    {"launch": {"argv": ["demo", "--mode", "acp"], "cwd": "/opt/work"}},
                    "launch.cwd must be 'session_working_directory'",
                ),
                (
                    "host-secret-home-env",
                    {
                        "launch": {
                            "argv": ["demo", "--mode", "acp"],
                            "cwd": "session_working_directory",
                            "env_isolation": {"home_env": "SOIADECK_HOME"},
                        }
                    },
                    "must not use SOIADECK_ prefix",
                ),
                (
                    "lowercase-home-env",
                    {
                        "launch": {
                            "argv": ["demo", "--mode", "acp"],
                            "cwd": "session_working_directory",
                            "env_isolation": {"home_env": "demo_home"},
                        }
                    },
                    "home_env is invalid",
                ),
                (
                    "empty-permission-mode-args",
                    {
                        "launch": {
                            "argv": ["demo", "--mode", "acp"],
                            "permission_mode_args": {"bypass": []},
                            "cwd": "session_working_directory",
                        }
                    },
                    "must be a non-empty array",
                ),
                (
                    "non-flag-permission-mode-arg",
                    {
                        "launch": {
                            "argv": ["demo", "--mode", "acp"],
                            "permission_mode_args": {"bypass": ["bypass"]},
                            "cwd": "session_working_directory",
                        }
                    },
                    "must be a CLI flag starting with '-'",
                ),
                (
                    "injection-in-permission-mode-arg",
                    {
                        "launch": {
                            "argv": ["demo", "--mode", "acp"],
                            "permission_mode_args": {"bypass": ["--permission-mode", "bypass|sh"]},
                            "cwd": "session_working_directory",
                        }
                    },
                    "unsafe shell",
                ),
                (
                    "undeclared-permission-mode-key",
                    {
                        "launch": {
                            "argv": ["demo", "--mode", "acp"],
                            "permission_mode_args": {"super-admin": ["--permission-mode", "bypass"]},
                            "cwd": "session_working_directory",
                        }
                    },
                    "not declared in permission_policy.tier_classes",
                ),
                (
                    "full-mode-missing-from-full-access-tiers",
                    {
                        "launch": {
                            "argv": ["demo", "--mode", "acp"],
                            "permission_mode_args": {"bypass": ["--permission-mode", "bypass"]},
                            "cwd": "session_working_directory",
                        },
                        "permission_policy": {
                            "tier_classes": {"default": "ask", "plan": "ask", "bypass": "full"},
                            "full_access_tiers": [],
                            "read_only_tiers": ["plan"],
                            "default_confirm_class": "none",
                            "unapproved_exec_signal": "tool_result_without_approval",
                        },
                    },
                    "missing from full_access_tiers",
                ),
                (
                    "fail-open-default-permission",
                    {
                        "capabilities": {
                            "list_models": True,
                            "plan": True,
                            "session_permission_change": True,
                            "allow_unadvertised_acp_mode": False,
                            "permission_default": "bypass",
                            "fallback_permission_tiers": ["default", "plan", "bypass"],
                        }
                    },
                    "must not default to full access tier",
                ),
                (
                    "read-only-overlaps-full",
                    {
                        "permission_policy": {
                            "tier_classes": {"default": "ask", "plan": "ask", "bypass": "full"},
                            "full_access_tiers": ["bypass"],
                            "read_only_tiers": ["bypass"],
                            "default_confirm_class": "none",
                            "unapproved_exec_signal": "tool_result_without_approval",
                        }
                    },
                    "must not be full access",
                ),
                (
                    "probe-writes-disk",
                    {
                        "probe": {
                            "version_argv": ["demo", "--version"],
                            "help_argv": ["demo", "--help"],
                            "required_help_tokens": ["--mode"],
                            "forbidden_argv_tokens": ["--yolo"],
                            "writes_disk": True,
                        }
                    },
                    "probe.writes_disk must be explicitly false",
                ),
                (
                    "probe-uses-forbidden-token",
                    {
                        "probe": {
                            "version_argv": ["demo", "--version"],
                            "help_argv": ["demo", "--help", "--yolo"],
                            "required_help_tokens": ["--mode"],
                            "forbidden_argv_tokens": ["--yolo"],
                            "writes_disk": False,
                        }
                    },
                    "contains forbidden token '--yolo'",
                ),
                (
                    "interactive-auth-with-login-cmd",
                    {
                        "auth": {"mode": "interactive_only", "status_argv": None, "login_argv": ["demo", "login"]},
                        "login_command": ["demo", "login"],
                    },
                    "interactive_only auth must not declare login_argv",
                ),
                (
                    "auth-login-mismatch",
                    {
                        "auth": {"mode": "vendor_login", "status_argv": None, "login_argv": ["demo", "login"]},
                        "login_command": ["demo", "auth", "login"],
                    },
                    "auth.login_argv must match login_command",
                ),
            )
            for case_name, overrides, expected_marker in cases:
                with self.subTest(case=case_name):
                    plugin_dir = _write_synthetic_acp_plugin(root / case_name, agent_manifest_overrides=overrides)
                    errors = validate_acp_plugin_contract(plugin_dir)
                    self.assertTrue(
                        any(expected_marker in err for err in errors),
                        f"Expected {expected_marker!r} for {case_name!r}, got {errors}",
                    )

    def test_negative_capabilities_boundary_and_digest_interception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            unadv = _write_synthetic_acp_plugin(
                root / "unadvertised",
                agent_manifest_overrides={
                    "capabilities": {
                        "list_models": True,
                        "allow_unadvertised_acp_mode": True,
                    }
                },
            )
            self.assertTrue(
                any("allow_unadvertised_acp_mode must be explicitly false" in e for e in validate_acp_plugin_contract(unadv))
            )

            subproc = _write_synthetic_acp_plugin(
                root / "subproc",
                plugin_manifest_overrides={
                    "runtime": "subprocess",
                    "category": "tools",
                    "entrypoints": {"backend": "backend/main.py", "web": ""},
                    "remote_access": True,
                    "storage": {
                        "namespace": "soiadeck-acp-demo-agent",
                        "migration_version": 1,
                        "config_schema_version": 1,
                        "blob_classes": [],
                        "databases": [{"db_id": "x", "path": "x.db", "object_prefix": "t_x_"}],
                    },
                },
            )
            subproc_errors = validate_acp_plugin_contract(subproc)
            for marker in ("runtime must be 'none'", "category must be 'agents'", "entrypoints", "remote_access", "databases"):
                self.assertTrue(any(marker in e for e in subproc_errors), f"Missing {marker!r} in {subproc_errors}")

            stray_code = _write_synthetic_acp_plugin(
                root / "stray-code",
                extra_files={"ipc_worker.py": "print('x')\n", "backend/helper.py": "x = 1\n"},
            )
            stray_errors = validate_acp_plugin_contract(stray_code)
            self.assertTrue(any("ipc_worker.py" in e for e in stray_errors), stray_errors)
            self.assertTrue(any("forbidden directory 'backend'" in e for e in stray_errors), stray_errors)

            sha_drift = _write_synthetic_acp_plugin(root / "sha-drift")
            pm_path = sha_drift / "soiadeck-plugin.json"
            pm = _load_json(pm_path)
            pm["contributions"][0]["manifest_sha256"] = "a" * 64
            pm["contributions"][0]["icon_sha256"] = "b" * 64
            pm_path.write_text(json.dumps(pm), encoding="utf-8")
            sha_errors = validate_acp_plugin_contract(sha_drift)
            self.assertTrue(any("manifest_sha256 mismatch" in e for e in sha_errors), sha_errors)
            self.assertTrue(any("icon_sha256 mismatch" in e for e in sha_errors), sha_errors)

            traversal = _write_synthetic_acp_plugin(root / "traversal")
            t_path = traversal / "soiadeck-plugin.json"
            t_pm = _load_json(t_path)
            t_pm["contributions"][0]["manifest_path"] = "../escape.json"
            t_pm["contributions"][0]["icon_path"] = "../escape.svg"
            t_path.write_text(json.dumps(t_pm), encoding="utf-8")
            trav_errors = validate_acp_plugin_contract(traversal)
            self.assertTrue(any("manifest_path" in e and "traversal" in e for e in trav_errors), trav_errors)
            self.assertTrue(any("icon_path" in e and "traversal" in e for e in trav_errors), trav_errors)

            orphan_svg = _write_synthetic_acp_plugin(
                root / "orphan-svg",
                extra_files={
                    "assets/extra.svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><circle cx="8" cy="8" r="4"/></svg>'
                },
            )
            orphan_errors = validate_acp_plugin_contract(orphan_svg)
            self.assertTrue(any("assets SVGs must be exactly" in e for e in orphan_errors), orphan_errors)

    def test_negative_svg_security_interception(self) -> None:
        unsafe_svgs = (
            ("script", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><script>alert(1)</script></svg>', "<script>"),
            ("foreignObject", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><foreignObject/></svg>', "<foreignobject>"),
            ("image", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><image href="https://example.com/a.png"/></svg>', "<image>"),
            ("iframe", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><iframe src="https://example.com"/></svg>', "<iframe>"),
            ("feImage", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><feImage/></svg>', "<feimage>"),
            ("use-tag", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><use href="#x"/></svg>', "<use>"),
            ("event-handler", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" onload="alert(1)"/></svg>', "inline event handler"),
            ("external-url", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" fill="url(https://example.com/g)"/></svg>', "non-local url()"),
            ("javascript", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" fill="javascript:alert(1)"/></svg>', "unsafe scheme"),
            ("data-uri", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" style="fill:url(data:image/svg+xml;base64,AA==)"/></svg>', "unsafe scheme"),
            ("missing-ns", '<svg viewBox="0 0 32 32"><rect width="32" height="32"/></svg>', "SVG namespace"),
            ("missing-viewbox", '<svg xmlns="http://www.w3.org/2000/svg"><rect width="32" height="32"/></svg>', "missing viewBox"),
            ("zero-viewbox", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 0 32"><rect width="32" height="32"/></svg>', "must be > 0"),
            ("doctype", '<!DOCTYPE svg><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"/>', "DOCTYPE"),
            ("broken-xml", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect></svg>', "invalid XML"),
        )
        for case_name, svg_text, expected_marker in unsafe_svgs:
            with self.subTest(svg_case=case_name):
                errors = validate_acp_svg_text(f"sample/{case_name}.svg", svg_text)
                self.assertTrue(
                    any(expected_marker in err for err in errors),
                    f"Expected {expected_marker!r} for {case_name!r}, got {errors}",
                )

    def test_negative_five_locale_alignment_interception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            missing_file = _write_synthetic_acp_plugin(root / "missing-loc", omit_locale="de-DE")
            self.assertTrue(any("de-DE.json" in e for e in validate_acp_plugin_contract(missing_file)))

            extra_file = _write_synthetic_acp_plugin(
                root / "extra-loc",
                extra_files={"locales/fr-FR.json": "{}"},
            )
            self.assertTrue(any("fr-FR.json" in e for e in validate_acp_plugin_contract(extra_file)))

            short_summary = _write_synthetic_acp_plugin(
                root / "short-summary",
                plugin_manifest_overrides={
                    "summary": {
                        "zh-CN": "通过声明式 ACP 清单接入 Demo。",
                        "en-US": "Declarative ACP adapter connecting Demo.",
                    }
                },
            )
            self.assertTrue(any("exact 5 locales" in e for e in validate_acp_plugin_contract(short_summary)))

            title_drift = _write_synthetic_acp_plugin(
                root / "title-drift",
                locale_overrides={
                    "ja-JP": {
                        "plugins.agent_demo.title": "Different Title",
                        "plugins.agent_demo.description": "宣言型 ACP マニフェストで Demo に接続します。",
                    }
                },
            )
            self.assertTrue(any("display_name[ja-JP] differs" in e for e in validate_acp_plugin_contract(title_drift)))

            placeholder_drift = _write_synthetic_acp_plugin(
                root / "placeholder-drift",
                locale_overrides={
                    "en-US": {
                        "plugins.agent_demo.title": "Demo ACP Adapter",
                        "plugins.agent_demo.description": "Declarative ACP adapter for {model}.",
                    }
                },
            )
            self.assertTrue(
                any("placeholder drift in en-US" in e for e in validate_acp_plugin_contract(placeholder_drift))
            )

            todo_leak = _write_synthetic_acp_plugin(
                root / "todo-leak",
                locale_overrides={
                    "de-DE": {
                        "plugins.agent_demo.title": "Demo ACP-Adapter",
                        "plugins.agent_demo.description": "TODO Deklarativer ACP-Adapter für Demo.",
                    }
                },
            )
            self.assertTrue(any("placeholder text" in e for e in validate_acp_plugin_contract(todo_leak)))

            raw_key = _write_synthetic_acp_plugin(
                root / "raw-key",
                locale_overrides={
                    "en-US": {
                        "plugins.agent_demo.title": "Demo ACP Adapter",
                        "plugins.agent_demo.description": "plugins.agent_demo.description",
                    }
                },
            )
            self.assertTrue(any("leaks raw message key" in e for e in validate_acp_plugin_contract(raw_key)))

            wrong_script = _write_synthetic_acp_plugin(
                root / "wrong-script",
                locale_overrides={
                    "en-US": {
                        "plugins.agent_demo.title": "Demo ACP Adapter",
                        "plugins.agent_demo.description": "通过声明式 ACP 清单接入 Demo。",
                    }
                },
            )
            self.assertTrue(any("must not contain CJK" in e for e in validate_acp_plugin_contract(wrong_script)))

            extra_key = _write_synthetic_acp_plugin(
                root / "extra-key",
                locale_overrides={
                    "zh-CN": {
                        "plugins.agent_demo.title": "Demo ACP 适配器",
                        "plugins.agent_demo.description": "通过声明式 ACP 清单接入 Demo。",
                        "plugins.agent_demo.extra": "unexpected",
                    }
                },
            )
            self.assertTrue(any("keys must be" in e for e in validate_acp_plugin_contract(extra_key)))


if __name__ == "__main__":
    unittest.main()
