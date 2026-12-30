#!/usr/bin/env python3
"""Offline Ed25519 release preparation and verification helper for soia-team/soiadeck-plugins."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

from build_package import compute_package_digest
from published_versions import check_index, check_publishable, published_versions

REPO_ROOT = Path(__file__).resolve().parent.parent


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_json_bytes(payload: object) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _ensure_key_outside_repo(key_file: Path, repo_root: Path) -> Path:
    resolved_key = key_file.resolve()
    resolved_repo = repo_root.resolve()
    if resolved_key == resolved_repo or resolved_key.is_relative_to(resolved_repo):
        raise ValueError("Refusing private key file located inside the repository tree")
    return resolved_key


_ARCHIVE_METADATA = frozenset({"checksums.txt", "signed-inventory.json"})
_REGISTRY_SCHEMA = "soiadeck.plugin-registry/v1"
_REVOCATIONS_SCHEMA = "soiadeck.plugin-revocations/v1"


def _signable_bytes(name: str, data: bytes, repo_root: Path) -> bytes:
    """Return the exact bytes to sign, or refuse anything that is not a recognised release file.

    Judged by content, never by file name or suffix. The caller must sign the returned bytes
    so the checked content and the signed content cannot differ.
    """
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.namelist()
            names = set(entries)
            if len(names) != len(entries):
                raise ValueError(f"Cannot sign {name}: archive has duplicate entry names")
            if "soiadeck-plugin.json" not in names:
                raise ValueError(f"Cannot sign {name}: archive has no soiadeck-plugin.json")
            manifest = json.loads(archive.read("soiadeck-plugin.json"))
            digests = {
                entry: hashlib.sha256(archive.read(entry)).hexdigest()
                for entry in sorted(names)
                if entry not in _ARCHIVE_METADATA and not entry.endswith("/")
            }
        check_publishable(
            published_versions(repo_root),
            str(manifest.get("plugin_id", "")),
            str(manifest.get("version", "")),
            {"package_digest": compute_package_digest(digests)},
            required=("package_digest",),
        )
        return data
    try:
        document = json.loads(data)
    except ValueError as exc:
        raise ValueError(f"Cannot sign {name}: not a plugin archive and not a JSON release document") from exc
    schema = document.get("schema") if isinstance(document, dict) else None
    if schema == _REGISTRY_SCHEMA:
        plugins = document.get("plugins")
        if not isinstance(plugins, list):
            raise ValueError(f"Cannot sign {name}: registry plugins must be a list")
        try:
            check_index(repo_root, plugins)
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f"Cannot sign {name}: malformed registry entry ({exc!r})") from exc
    elif schema != _REVOCATIONS_SCHEMA:
        raise ValueError(f"Cannot sign {name}: unrecognised or missing schema")
    return _canonical_json_bytes(document)


def prepare_to_sign_manifest(
    registry_path: Path,
    revocations_path: Path,
    zip_paths: list[Path],
    output_path: Path,
) -> dict[str, object]:
    """Create canonical unsigned release manifest listing SHA-256 digests to sign offline."""
    if not registry_path.is_file():
        raise ValueError(f"Missing registry file: {registry_path}")
    if not revocations_path.is_file():
        raise ValueError(f"Missing revocations file: {revocations_path}")
    artifacts: list[dict[str, object]] = []
    for zip_path in sorted(zip_paths, key=lambda p: p.name):
        if not zip_path.is_file():
            raise ValueError(f"Missing package archive: {zip_path}")
        artifacts.append(
            {
                "filename": zip_path.name,
                "size_bytes": zip_path.stat().st_size,
                "sha256": _sha256_file(zip_path),
            }
        )
    payload: dict[str, object] = {
        "schema": "soiadeck.release-to-sign/v1",
        "signing_status": "unsigned",
        "registry": {"path": "registry.json", "sha256": _sha256_file(registry_path)},
        "revocations": {"path": "revocations.json", "sha256": _sha256_file(revocations_path)},
        "artifacts": artifacts,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def _load_signing_key_bytes(raw_text: str) -> bytes:
    cleaned = raw_text.strip()
    if len(cleaned) == 64:
        return bytes.fromhex(cleaned)
    decoded = base64.b64decode(cleaned, validate=True)
    if len(decoded) not in (32, 64):
        raise ValueError("Ed25519 private key must decode to 32-byte seed or 64-byte key")
    return decoded[:32]


def parse_signature_file(sig_path: Path) -> tuple[str | None, str]:
    """Parse a detached signature file in canonical JSON {key_id, signature} or legacy raw Base64 format."""
    if not sig_path.is_file():
        raise ValueError(f"Missing signature file: {sig_path}")
    sig_text = sig_path.read_text(encoding="utf-8").strip()
    if not sig_text:
        raise ValueError(f"Empty signature file: {sig_path.name}")
    embedded_key_id: str | None = None
    if sig_text.startswith("{"):
        try:
            payload = json.loads(sig_text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in signature file {sig_path.name}: {exc}") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"Signature file {sig_path.name} must contain a JSON object")
        raw_key_id = payload.get("key_id")
        raw_sig = payload.get("signature")
        if not isinstance(raw_key_id, str) or not raw_key_id.strip():
            raise ValueError(f"Signature file {sig_path.name} missing non-empty key_id")
        if not isinstance(raw_sig, str) or not raw_sig.strip():
            raise ValueError(f"Signature file {sig_path.name} missing non-empty signature")
        embedded_key_id = raw_key_id.strip()
        sig_b64 = raw_sig.strip()
    else:
        sig_b64 = sig_text
    try:
        sig_bytes = base64.b64decode(sig_b64, validate=True)
    except Exception as exc:
        raise ValueError(f"Invalid Base64 signature in {sig_path.name}: {exc}") from exc
    if len(sig_bytes) != 64:
        raise ValueError(f"Invalid Ed25519 signature length in {sig_path.name}: expected 64 bytes, got {len(sig_bytes)}")
    return embedded_key_id, sig_b64


def sign_file_offline(
    input_path: Path,
    key_file: Path,
    output_path: Path,
    *,
    repo_root: Path = REPO_ROOT,
    key_id: str | None = None,
) -> None:
    """Sign an input file using an external offline Ed25519 key (PyNaCl restricted to tools/)."""
    safe_key_path = _ensure_key_outside_repo(key_file, repo_root)
    target_bytes = _signable_bytes(input_path.name, input_path.read_bytes(), repo_root)
    if not safe_key_path.is_file():
        raise ValueError(f"Private key file does not exist: {safe_key_path}")
    try:
        from nacl.signing import SigningKey  # type: ignore
    except ImportError as exc:
        raise RuntimeError("PyNaCl is required in tools/ only for --sign/--verify") from exc

    publishers_path = repo_root / "keys" / "official-publishers.json"
    resolved_key_id = key_id
    if resolved_key_id is None and publishers_path.is_file():
        resolved_key_id = _active_key_id_for(safe_key_path, publishers_path)
    if not resolved_key_id:
        raise ValueError("Unable to determine key_id; pass --key-id or ensure keys/official-publishers.json matches")

    seed = _load_signing_key_bytes(safe_key_path.read_text(encoding="utf-8"))
    signing_key = SigningKey(seed)
    sig_b64 = base64.b64encode(signing_key.sign(target_bytes).signature).decode("ascii")
    # Always emit JSON {key_id, signature} so hosts can distinguish unknown keys from bad signatures.
    text = json.dumps({"key_id": resolved_key_id, "signature": sig_b64})
    output_path.write_text(text + "\n", encoding="utf-8")


def verify_signature(input_path: Path, sig_path: Path, key_id: str, *, publishers_path: Path) -> None:
    """Verify an Ed25519 detached signature against an active public key in official-publishers.json."""
    pubs_doc = json.loads(publishers_path.read_text(encoding="utf-8"))
    matched = next(
        (entry for entry in pubs_doc.get("publishers", []) if isinstance(entry, dict) and entry.get("key_id") == key_id),
        None,
    )
    if matched is None:
        raise ValueError(f"Unknown key_id: {key_id}")
    if matched.get("status") != "active":
        raise ValueError(f"Publisher key '{key_id}' is not active (status={matched.get('status')})")
    try:
        from nacl.signing import VerifyKey  # type: ignore
    except ImportError as exc:
        raise RuntimeError("PyNaCl is required in tools/ only for --sign/--verify") from exc

    verify_key = VerifyKey(base64.b64decode(str(matched["public_key_b64"])))
    target_bytes = input_path.read_bytes()
    if input_path.suffix.lower() == ".json":
        target_bytes = _canonical_json_bytes(json.loads(target_bytes.decode("utf-8")))
    embedded_key_id, sig_b64 = parse_signature_file(sig_path)
    if embedded_key_id is not None and embedded_key_id != key_id:
        raise ValueError(f"{sig_path.name} was signed by '{embedded_key_id}', not '{key_id}'")
    sig_bytes = base64.b64decode(sig_b64, validate=True)
    verify_key.verify(target_bytes, sig_bytes)


def verify_detached_signature(
    input_path: Path,
    sig_path: Path,
    *,
    publishers_path: Path,
    expected_key_id: str | None = None,
) -> str:
    """Verify a JSON or legacy raw-Base64 detached signature and return the verified key_id."""
    embedded_key_id, _ = parse_signature_file(sig_path)
    if embedded_key_id is not None:
        if expected_key_id is not None and embedded_key_id != expected_key_id:
            raise ValueError(f"{sig_path.name} was signed by '{embedded_key_id}', not '{expected_key_id}'")
        verify_signature(input_path, sig_path, embedded_key_id, publishers_path=publishers_path)
        return embedded_key_id
    if expected_key_id is not None:
        verify_signature(input_path, sig_path, expected_key_id, publishers_path=publishers_path)
        return expected_key_id
    pubs_doc = json.loads(publishers_path.read_text(encoding="utf-8"))
    active_ids = [
        str(entry["key_id"])
        for entry in pubs_doc.get("publishers", [])
        if isinstance(entry, dict) and entry.get("status") == "active" and entry.get("key_id")
    ]
    if not active_ids:
        raise ValueError("No active publisher keys found in official-publishers.json")
    last_error: Exception | None = None
    for candidate_id in active_ids:
        try:
            verify_signature(input_path, sig_path, candidate_id, publishers_path=publishers_path)
            return candidate_id
        except RuntimeError:
            raise
        except Exception as exc:
            last_error = exc
    raise ValueError(f"{sig_path.name} failed verification against active publisher keys: {last_error}")


def _public_key_from_file(key_file: Path) -> bytes:
    from nacl.signing import SigningKey  # type: ignore

    seed = _load_signing_key_bytes(key_file.read_text(encoding="utf-8"))
    return bytes(SigningKey(seed).verify_key)


def _active_key_id_for(key_file: Path, publishers_path: Path) -> str:
    """Return the key_id of the active publisher entry that matches the private key file."""
    public_key_b64 = base64.b64encode(_public_key_from_file(key_file)).decode("ascii")
    publishers = json.loads(publishers_path.read_text(encoding="utf-8"))["publishers"]
    matched = [entry for entry in publishers if entry.get("public_key_b64") == public_key_b64]
    if not matched:
        raise ValueError("The private key does not match any public key in official-publishers.json")
    if matched[0].get("status") != "active":
        raise ValueError(f"Publisher key '{matched[0]['key_id']}' is not active (status={matched[0].get('status')})")
    return str(matched[0]["key_id"])


def _listed_packages(registry: dict[str, object], key_id: str) -> dict[str, dict[str, object]]:
    """Map archive file names to their index entries, refusing entries the key cannot sign."""
    listed: dict[str, dict[str, object]] = {}
    for plugin in registry["plugins"]:  # type: ignore[attr-defined]
        for version in plugin["versions"]:
            name = f"{plugin['plugin_id']}-{version['version']}.zip"
            if version["key_id"] != key_id:
                raise ValueError(f"{name}: index names key '{version['key_id']}', not '{key_id}'")
            if str(version["signature_url"]).rsplit("/", 1)[-1] != f"{name}.{key_id}.sig":
                raise ValueError(f"{name}: index signature_url must end with '{name}.{key_id}.sig'")
            listed[name] = version
    return listed


def sign_market(repo_root: Path, zip_dir: Path, key_file: Path, output_dir: Path) -> list[str]:
    """Sign the index, the revocation list and every listed package, or write nothing at all."""
    safe_key_path = _ensure_key_outside_repo(key_file, repo_root)
    if not safe_key_path.is_file():
        raise ValueError(f"Private key file does not exist: {safe_key_path}")
    registry = json.loads((repo_root / "registry.json").read_text(encoding="utf-8"))
    check_index(repo_root, registry["plugins"])
    publishers_path = repo_root / "keys" / "official-publishers.json"
    key_id = _active_key_id_for(safe_key_path, publishers_path)
    listed = _listed_packages(registry, key_id)

    archives: dict[str, Path] = {}
    for name, version in listed.items():
        archive = next(iter(sorted(zip_dir.rglob(name))), None)
        if archive is None:
            raise ValueError(f"{name}: archive not found under {zip_dir}")
        if _sha256_file(archive) != version["archive_sha256"] or archive.stat().st_size != version["size_bytes"]:
            raise ValueError(f"{name}: archive does not match archive_sha256/size_bytes in registry.json")
        archives[name] = archive

    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError(f"Output directory must be empty: {output_dir}")
    targets = {f"{name}.{key_id}.sig": path for name, path in archives.items()}
    targets["registry.json.sig"] = repo_root / "registry.json"
    targets["revocations.json.sig"] = repo_root / "revocations.json"
    with tempfile.TemporaryDirectory() as tmp:
        staged = Path(tmp)
        for sig_name, source in targets.items():
            sign_file_offline(source, safe_key_path, staged / sig_name, repo_root=repo_root, key_id=key_id)
            verify_signature(source, staged / sig_name, key_id, publishers_path=publishers_path)
        output_dir.mkdir(parents=True, exist_ok=True)
        for sig_name in targets:
            shutil.copyfile(staged / sig_name, output_dir / sig_name)
    return sorted(targets)


def verify_market(repo_root: Path, zip_dir: Path, sig_dir: Path) -> list[str]:
    """Verify every signature sign_market() produces, using public keys only."""
    publishers_path = repo_root / "keys" / "official-publishers.json"
    registry = json.loads((repo_root / "registry.json").read_text(encoding="utf-8"))
    checked: list[str] = []
    for plugin in registry["plugins"]:
        for version in plugin["versions"]:
            name = f"{plugin['plugin_id']}-{version['version']}.zip"
            archive = next(iter(sorted(zip_dir.rglob(name))), None)
            if archive is None or _sha256_file(archive) != version["archive_sha256"]:
                raise ValueError(f"{name}: archive is missing or does not match registry.json")
            sig_name = f"{name}.{version['key_id']}.sig"
            verify_signature(archive, sig_dir / sig_name, version["key_id"], publishers_path=publishers_path)
            checked.append(sig_name)
    for name in ("registry.json", "revocations.json"):
        sig_path = sig_dir / f"{name}.sig"
        verify_detached_signature(repo_root / name, sig_path, publishers_path=publishers_path)
        checked.append(sig_path.name)
    return checked


def run_self_test() -> None:
    """Verify --prepare output, signature parsing, and repo-key refusal without generating any private keys."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        reg = root / "registry.json"
        rev = root / "revocations.json"
        out = root / "release.to-sign.json"
        reg.write_text('{"schema":"soiadeck.plugin-registry/v1","plugins":[]}\n', encoding="utf-8")
        rev.write_text('{"schema":"soiadeck.plugin-revocations/v1","revocations":[]}\n', encoding="utf-8")
        prepared = prepare_to_sign_manifest(reg, rev, [], out)
        if prepared.get("signing_status") != "unsigned":
            raise AssertionError("Prepared release manifest must have signing_status=unsigned")

        inside_repo_key = REPO_ROOT / "keys" / "forbidden-test.key"
        try:
            _ensure_key_outside_repo(inside_repo_key, REPO_ROOT)
        except ValueError:
            pass
        else:
            raise AssertionError("Expected private key path inside repo to be rejected")

        dummy_sig_b64 = base64.b64encode(b"\x00" * 64).decode("ascii")
        json_sig = root / "json.sig"
        json_sig.write_text(json.dumps({"key_id": "test-key", "signature": dummy_sig_b64}) + "\n", encoding="utf-8")
        if parse_signature_file(json_sig) != ("test-key", dummy_sig_b64):
            raise AssertionError("Expected JSON detached signature to parse cleanly")

        raw_sig = root / "raw.sig"
        raw_sig.write_text(dummy_sig_b64 + "\n", encoding="utf-8")
        if parse_signature_file(raw_sig) != (None, dummy_sig_b64):
            raise AssertionError("Expected legacy raw Base64 signature to parse cleanly")

        for bad_name, bad_content in (
            ("empty.sig", "\n"),
            ("short.sig", base64.b64encode(b"\x00" * 16).decode("ascii") + "\n"),
            ("bad_json.sig", '{"key_id": "test-key"}\n'),
            ("not_b64.sig", "!!!not-base64!!!\n"),
        ):
            bad_path = root / bad_name
            bad_path.write_text(bad_content, encoding="utf-8")
            try:
                parse_signature_file(bad_path)
            except ValueError:
                pass
            else:
                raise AssertionError(f"Expected invalid signature {bad_name} to be rejected")

    print("SIGN_RELEASE_SELF_TEST: OK")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline Ed25519 release manifest and signature tool.")
    parser.add_argument("--prepare", action="store_true", help="Emit unsigned .to-sign.json manifest")
    parser.add_argument("--sign", action="store_true", help="Sign file with external Owner Ed25519 key")
    parser.add_argument("--verify", action="store_true", help="Verify signature against official-publishers.json")
    parser.add_argument("--sign-market", action="store_true", help="Sign index, revocations and all listed packages")
    parser.add_argument("--verify-market", action="store_true", help="Verify everything --sign-market produced")
    parser.add_argument("--zip-dir", type=Path, help="Directory holding the published .zip archives")
    parser.add_argument("--sig-dir", type=Path, help="Signature directory: output of --sign-market")
    parser.add_argument("--self-test", action="store_true", help="Run offline preparation self-test")
    parser.add_argument("--registry", type=Path, default=REPO_ROOT / "registry.json")
    parser.add_argument("--revocations", type=Path, default=REPO_ROOT / "revocations.json")
    parser.add_argument("--zip", type=Path, action="append", default=[])
    parser.add_argument("--input", type=Path)
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--sig", type=Path)
    parser.add_argument("--key-id", type=str)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    if args.self_test:
        run_self_test()
        return 0
    if args.sign_market or args.verify_market:
        if not args.zip_dir or not args.sig_dir or (args.sign_market and not args.key_file):
            parser.error("--sign-market requires --zip-dir, --key-file and --sig-dir; --verify-market omits --key-file")
        if args.sign_market:
            sign_market(REPO_ROOT, args.zip_dir, args.key_file, args.sig_dir)
        names = verify_market(REPO_ROOT, args.zip_dir, args.sig_dir)
        print("\n".join(f"VERIFIED: {name}" for name in names))
        print(f"MARKET_SIGNATURES: OK count={len(names)}")
        return 0
    if args.prepare:
        if not args.output:
            parser.error("--prepare requires --output")
        prepare_to_sign_manifest(args.registry, args.revocations, args.zip, args.output)
        print(f"PREPARED_TO_SIGN: {args.output}")
        return 0
    if args.sign:
        if not args.input or not args.key_file or not args.output:
            parser.error("--sign requires --input, --key-file, and --output")
        sign_file_offline(args.input, args.key_file, args.output, repo_root=REPO_ROOT, key_id=args.key_id)
        print(f"SIGNED_OFFLINE: {args.output}")
        return 0
    if args.verify:
        if not args.input or not args.sig or not args.key_id:
            parser.error("--verify requires --input, --sig, and --key-id")
        verify_signature(
            args.input,
            args.sig,
            args.key_id,
            publishers_path=REPO_ROOT / "keys" / "official-publishers.json",
        )
        print(f"VERIFIED_SIGNATURE: {args.input.name} key_id={args.key_id}")
        return 0

    parser.error("Specify one of --sign-market, --verify-market, --prepare, --sign, --verify, or --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main())
