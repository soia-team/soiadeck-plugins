"""Pure-stdlib release packaging, metadata consistency, and runtime isolation self-tests."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

_PLUGIN_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _PLUGIN_DIR.parents[1]
_TOOLS_DIR = _REPO_ROOT / "tools"
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

from build_package import build_plugin_package, compute_package_digest  # noqa: E402
from sign_release import _ensure_key_outside_repo, prepare_to_sign_manifest  # noqa: E402
import web_bundle  # noqa: E402


def _resolve_package_source_dir(tmp_path: Path) -> tuple[Path, bool]:
    """Return _PLUGIN_DIR when web/dist is built, or stage an isolated copy for clean checkouts."""
    if (_PLUGIN_DIR / "web" / "dist" / web_bundle.BUILD_INFO).is_file():
        return _PLUGIN_DIR, False
    web_bundle.released_dist_digests(_PLUGIN_DIR)
    staged = tmp_path / _PLUGIN_DIR.name
    shutil.copytree(
        _PLUGIN_DIR,
        staged,
        ignore=shutil.ignore_patterns("tests", "__pycache__", "*.pyc"),
    )
    dist_dir = staged / "web" / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    for name in web_bundle.WEB_DIST_FILES:
        (dist_dir / name).write_text(f"/* test placeholder for {name} */\n", encoding="utf-8")
    lock_doc = web_bundle.read_lock_doc(staged)
    info = {
        "source_digest": web_bundle.source_digest(staged),
        "host_commit": lock_doc["host_commit"],
        "files": web_bundle.dist_digests(staged),
    }
    if "sdk_digest" in lock_doc:
        info["sdk_digest"] = lock_doc["sdk_digest"]
    (dist_dir / web_bundle.BUILD_INFO).write_text(
        json.dumps(info, indent=2) + "\n",
        encoding="utf-8",
    )
    return staged, True


def _read_ready_line(proc: subprocess.Popen[str], timeout_s: float = 5.0) -> dict[str, object]:
    """Read initial JSON readiness line from main.py stdout with a bounded selector wait."""
    if proc.stdout is None:
        raise AssertionError("Subprocess stdout missing")
    sel = selectors.DefaultSelector()
    sel.register(proc.stdout, selectors.EVENT_READ)
    deadline = time.monotonic() + timeout_s
    try:
        while time.monotonic() < deadline:
            events = sel.select(timeout=max(0.05, deadline - time.monotonic()))
            if not events:
                continue
            line = proc.stdout.readline()
            if line:
                return json.loads(line)
            if proc.poll() is not None:
                break
    finally:
        sel.close()
    stderr_out = proc.stderr.read() if proc.stderr is not None else ""
    raise AssertionError(f"Timed out waiting for browser-host readiness line; stderr={stderr_out!r}")


class BrowserHostP16ReleaseTests(unittest.TestCase):
    """Validate browser-host manifest boundaries, deterministic packaging, and isolated runtime."""

    def test_manifest_security_invariants(self) -> None:
        manifest = json.loads((_PLUGIN_DIR / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schema"], "soiadeck.plugin-manifest/v2")
        self.assertEqual(manifest["plugin_id"], "browser-host")
        self.assertEqual(manifest["runtime"], "subprocess")
        self.assertEqual(manifest["trust_tier"], "verified-market")
        self.assertLessEqual(int(manifest["memory_limit_mb"]), 512)
        self.assertEqual(manifest["entrypoints"]["backend"], "backend/main.py")
        self.assertFalse(manifest["storage"].get("databases"))
        interfaces = manifest["interfaces"]
        self.assertGreaterEqual(len(interfaces), 12)
        for iface in interfaces:
            self.assertEqual(iface.get("ingress", "local"), "local")
            self.assertNotEqual(iface.get("remote_access"), True)

    def test_deterministic_package_matches_release_metadata_and_registry(self) -> None:
        manifest = json.loads((_PLUGIN_DIR / "soiadeck-plugin.json").read_text(encoding="utf-8"))
        release_meta = json.loads((_PLUGIN_DIR / "release-metadata.json").read_text(encoding="utf-8"))
        registry_doc = json.loads((_REPO_ROOT / "registry.json").read_text(encoding="utf-8"))
        reg_entry = next(
            (p for p in registry_doc["plugins"] if p["plugin_id"] == "browser-host"),
            None,
        )
        self.assertIsNotNone(reg_entry)
        assert reg_entry is not None
        self.assertEqual(release_meta["versions"], reg_entry["versions"])

        source_version = manifest["version"]
        released_meta = next(
            (row for row in release_meta["versions"] if row.get("version") == source_version),
            None,
        )
        with tempfile.TemporaryDirectory(prefix="sd-p16-pkg-") as tmp_dir:
            tmp_path = Path(tmp_dir)
            pkg_source, used_staged_web = _resolve_package_source_dir(tmp_path)
            built1 = build_plugin_package(pkg_source, tmp_path / "out1")
            built2 = build_plugin_package(pkg_source, tmp_path / "out2")
            self.assertEqual(built1["version"], source_version)
            self.assertEqual(built1["archive_sha256"], built2["archive_sha256"])
            self.assertEqual(built1["size_bytes"], built2["size_bytes"])
            self.assertEqual(built1["package_digest"], built2["package_digest"])
            self.assertEqual(built1["manifest_digest"], built2["manifest_digest"])
            if released_meta is not None and not used_staged_web:
                self.assertEqual(built1["size_bytes"], released_meta["size_bytes"])
                self.assertEqual(built1["archive_sha256"], released_meta["archive_sha256"])
                self.assertEqual(built1["package_digest"], released_meta["package_digest"])
                self.assertEqual(built1["manifest_digest"], released_meta["manifest_digest"])
            elif released_meta is None:
                self.assertNotEqual(source_version, release_meta["versions"][0]["version"])

            zip_path = Path(str(built1["zip_path"]))
            with zipfile.ZipFile(zip_path, "r") as zf:
                inventory = json.loads(zf.read("signed-inventory.json").decode("utf-8"))
                self.assertEqual(inventory["signing_status"], "unsigned")
                self.assertEqual(inventory["package_digest"], built1["package_digest"])
                self.assertEqual(inventory["manifest_digest"], built1["manifest_digest"])
                recomputed = {
                    rel: hashlib.sha256(zf.read(rel)).hexdigest()
                    for rel in sorted(inventory["files"])
                }
                self.assertEqual(recomputed, inventory["files"])
                self.assertEqual(compute_package_digest(recomputed), built1["package_digest"])

            prep_out = tmp_path / "release.to-sign.json"
            prepared = prepare_to_sign_manifest(
                _REPO_ROOT / "registry.json",
                _REPO_ROOT / "revocations.json",
                [zip_path],
                prep_out,
            )
            self.assertEqual(prepared["signing_status"], "unsigned")
            self.assertEqual(prepared["artifacts"][0]["sha256"], built1["archive_sha256"])
            with self.assertRaises(ValueError):
                _ensure_key_outside_repo(_REPO_ROOT / "keys" / "forbidden.key", _REPO_ROOT)

    def test_subprocess_runtime_auth_port_file_and_clean_exit(self) -> None:
        main_py = _PLUGIN_DIR / "backend" / "main.py"
        with tempfile.TemporaryDirectory(prefix="sd-p16-proc-") as tmp_dir:
            root = Path(tmp_dir)
            data_dir = root / "data"
            port_file = root / "runtime" / "plugin.port"
            token = "p16-proxy-token-verify"
            clean_env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(root / "home"),
                "PLUGIN_ID": "browser-host",
                "PLUGIN_VERSION": "0.1.0",
                "PLUGIN_DATA_DIR": str(data_dir),
                "PLUGIN_BIND_HOST": "127.0.0.1",
                "PLUGIN_BIND_PORT": "0",
                "PLUGIN_PORT_FILE": str(port_file),
                "PLUGIN_PROXY_TOKEN": token,
            }
            proc = subprocess.Popen(
                [sys.executable, str(main_py)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=clean_env,
            )
            try:
                ready = _read_ready_line(proc)
                self.assertEqual(ready["event"], "ready")
                port = int(ready["port"])
                self.assertGreater(port, 1024)
                self.assertEqual(stat.S_IMODE(os.stat(port_file).st_mode), 0o600)
                self.assertEqual(json.loads(port_file.read_text(encoding="utf-8"))["port"], port)

                for bad_headers in ({}, {"X-SoiaDeck-Proxy-Token": "wrong-token"}):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                    try:
                        conn.request("GET", "/_internal/health", headers=bad_headers)
                        resp = conn.getresponse()
                        resp.read()
                        self.assertEqual(resp.status, 403)
                    finally:
                        conn.close()

                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                try:
                    conn.request(
                        "GET",
                        "/_internal/health",
                        headers={"X-SoiaDeck-Proxy-Token": token},
                    )
                    resp = conn.getresponse()
                    health = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(resp.status, 200)
                    self.assertIn("state", health)
                finally:
                    conn.close()

                for ctrl_action, expected_mode in (
                    ("takeover", "human_takeover"),
                    ("handback", "agent_active"),
                ):
                    ctrl_body = json.dumps({"session_id": "s-p16", "action": ctrl_action}).encode("utf-8")
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                    try:
                        conn.request(
                            "POST",
                            "/api/plugins/browser-host/control",
                            body=ctrl_body,
                            headers={
                                "X-SoiaDeck-Proxy-Token": token,
                                "Content-Type": "application/json",
                                "Content-Length": str(len(ctrl_body)),
                            },
                        )
                        resp = conn.getresponse()
                        ctrl_payload = json.loads(resp.read().decode("utf-8"))
                        self.assertEqual(resp.status, 200)
                        self.assertEqual(ctrl_payload.get("state") or ctrl_payload.get("mode"), expected_mode)
                    finally:
                        conn.close()

                body = json.dumps({"session_id": "s-p16", "action": "click", "x": 0.5, "y": 0.5}).encode("utf-8")
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3.0)
                try:
                    conn.request(
                        "POST",
                        "/api/plugins/browser-host/input",
                        body=body,
                        headers={
                            "X-SoiaDeck-Proxy-Token": token,
                            "Content-Type": "application/json",
                            "Content-Length": str(len(body)),
                        },
                    )
                    resp = conn.getresponse()
                    err_payload = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(resp.status, 409)
                    self.assertEqual(err_payload["code"], "browser.takeover_required")
                finally:
                    conn.close()
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                    proc.wait(timeout=5.0)
                for pipe in (proc.stdout, proc.stderr):
                    if pipe is not None:
                        pipe.close()
            self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
