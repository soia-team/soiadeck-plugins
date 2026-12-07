#!/usr/bin/env python3
"""Offline Ed25519 release preparation and verification helper for soia-team/soiadeck-plugins."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys
import tempfile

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


def sign_file_offline(input_path: Path, key_file: Path, output_path: Path, *, repo_root: Path = REPO_ROOT) -> None:
    """Sign an input file using an external offline Ed25519 key (PyNaCl restricted to tools/)."""
    safe_key_path = _ensure_key_outside_repo(key_file, repo_root)
    if not safe_key_path.is_file():
        raise ValueError(f"Private key file does not exist: {safe_key_path}")
    try:
        from nacl.signing import SigningKey  # type: ignore
    except ImportError as exc:
        raise RuntimeError("PyNaCl is required in tools/ only for --sign/--verify") from exc

    seed = _load_signing_key_bytes(safe_key_path.read_text(encoding="utf-8"))
    signing_key = SigningKey(seed)
    target_bytes = input_path.read_bytes()
    if input_path.suffix.lower() == ".json":
        target_bytes = _canonical_json_bytes(json.loads(target_bytes.decode("utf-8")))
    sig_b64 = base64.b64encode(signing_key.sign(target_bytes).signature).decode("ascii")
    output_path.write_text(sig_b64 + "\n", encoding="utf-8")


def verify_signature(input_path: Path, sig_path: Path, key_id: str, *, publishers_path: Path) -> None:
    """Verify an Ed25519 detached signature against an active public key in official-publishers.json."""
    pubs_doc = json.loads(publishers_path.read_text(encoding="utf-8"))
    matched = next(
        (entry for entry in pubs_doc.get("publishers", []) if isinstance(entry, dict) and entry.get("key_id") == key_id),
        None,
    )
    if matched is None:
        raise ValueError(f"Unknown key_id: {key_id}")
    if matched.get("status") in {"placeholder", "revoked"}:
        raise ValueError(f"Publisher key '{key_id}' is not active (status={matched.get('status')})")
    try:
        from nacl.signing import VerifyKey  # type: ignore
    except ImportError as exc:
        raise RuntimeError("PyNaCl is required in tools/ only for --sign/--verify") from exc

    verify_key = VerifyKey(base64.b64decode(str(matched["public_key_b64"])))
    target_bytes = input_path.read_bytes()
    if input_path.suffix.lower() == ".json":
        target_bytes = _canonical_json_bytes(json.loads(target_bytes.decode("utf-8")))
    sig_bytes = base64.b64decode(sig_path.read_text(encoding="utf-8").strip())
    verify_key.verify(target_bytes, sig_bytes)


def run_self_test() -> None:
    """Verify --prepare output and repo-key refusal without generating any private keys."""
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

    print("SIGN_RELEASE_SELF_TEST: OK")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline Ed25519 release manifest and signature tool.")
    parser.add_argument("--prepare", action="store_true", help="Emit unsigned .to-sign.json manifest")
    parser.add_argument("--sign", action="store_true", help="Sign file with external Owner Ed25519 key")
    parser.add_argument("--verify", action="store_true", help="Verify signature against official-publishers.json")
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
    if args.prepare:
        if not args.output:
            parser.error("--prepare requires --output")
        prepare_to_sign_manifest(args.registry, args.revocations, args.zip, args.output)
        print(f"PREPARED_TO_SIGN: {args.output}")
        return 0
    if args.sign:
        if not args.input or not args.key_file or not args.output:
            parser.error("--sign requires --input, --key-file, and --output")
        sign_file_offline(args.input, args.key_file, args.output, repo_root=REPO_ROOT)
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

    parser.error("Specify one of --prepare, --sign, --verify, or --self-test")
    return 2


if __name__ == "__main__":
    sys.exit(main())
