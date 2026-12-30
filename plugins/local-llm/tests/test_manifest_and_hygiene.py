"""Manifest contract, read-only health probe contracts, and hygiene tests for local-llm."""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PLUGIN_ROOT.parent.parent
TOOLS_DIR = REPO_ROOT / "tools"
SCHEMAS_DIR = REPO_ROOT / "schemas"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

from backend import runtime_context  # noqa: E402
from backend.adapters.gateway_credential import GatewayCredential  # noqa: E402
from backend.adapters.write_gate import WriteGate  # noqa: E402
from backend.api import commands, routes  # noqa: E402
from backend.api.query import Query  # noqa: E402
from backend.errors import ApiError  # noqa: E402
from backend.gateway.server import BOUNDARY, GatewayServer  # noqa: E402
from backend.service import log_service  # noqa: E402

FORBIDDEN_TOP_LEVEL_FIELDS = frozenset({
    "remote_access",
    "sql_migrations",
    "custom_migrations",
    "private_key",
    "secret_key",
})
EXPECTED_PLATFORM_CAPS = (
    "platform.local-models:context",
    "platform.model-gateway:control",
    "platform.host-readings:read",
    "platform.model-settings:read",
    "platform.model-settings:request-write",
    "platform.shell:pick-directory",
    "platform.shell:open-link",
    "platform.shell:export-text",
)
POSIX_HOME_PATTERN = re.compile(r"/(?:Us" + r"ers|ho" + r"me)/[A-Za-z0-9._-]+")
SECRET_TOKEN_PATTERN = re.compile(
    r"\b(?:sk|hf|ghp|gho|ghs|xox[abp])[-_][A-Za-z0-9_-]{12,}|\bAKIA[0-9A-Z]{16}\b"
)
TASK_ID_PATTERN = re.compile(r"\bG0\.\d+\.\d+\.\d+\.\d+\b")
# Existing redaction test fixtures intentionally embed one synthetic dummy prefix.
ALLOWED_SYNTHETIC_SECRETS = frozenset({"sk-" + "abcdefghijklmnopqrstuvwxyz0123456789"})
REQUIRED_PLACEHOLDERS = (
    "<SOIADECK_HOME>",
    "<USER_HOME>",
    "<MODEL_DIR>",
    "<MODEL_LOGS_DIR>",
    "<PLUGIN_DATA_DIR>",
    "<PLUGIN_CONFIG_DIR>",
    "<PLUGIN_LOGS_DIR>",
)


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_verify_repo():
    spec = importlib.util.spec_from_file_location("verify_repo", TOOLS_DIR / "verify_repo.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _build_manifest_validator(schema: dict, cap_schema: dict):
    try:
        import jsonschema  # type: ignore
    except ImportError:
        return None
    try:
        from referencing import Registry, Resource  # type: ignore

        reg = Registry().with_resources(
            [
                (manifest_id, Resource.from_contents(doc))
                for manifest_id, doc in ((schema["$id"], schema), (cap_schema["$id"], cap_schema))
            ]
        )
        return jsonschema.Draft202012Validator(schema, registry=reg)
    except ImportError:
        store = {cap_schema["$id"]: cap_schema}
        resolver = jsonschema.RefResolver.from_schema(schema, store=store)
        return jsonschema.Draft202012Validator(schema, resolver=resolver)


class _StubUpstream:
    def __init__(self, target_port: int):
        self._target = SimpleNamespace(port=target_port, wire="stub-model")

    def targets(self):
        return [self._target]

    def running(self, targets, *, force: bool = False):
        return list(targets)


class _StubAdmission:
    def journal(self, _entry: dict) -> None:
        return


class TestManifestAndReadmeContracts(unittest.TestCase):
    def test_manifest_fields_schema_and_route_parity(self) -> None:
        manifest = _load_json(PLUGIN_ROOT / "soiadeck-plugin.json")
        schema = _load_json(SCHEMAS_DIR / "plugin-manifest-v2.schema.json")
        cap_schema = _load_json(SCHEMAS_DIR / "capability-descriptor.schema.json")
        verify_repo = _load_verify_repo()

        self.assertEqual(manifest["schema"], "soiadeck.plugin-manifest/v2")
        self.assertEqual(manifest["plugin_id"], "local-llm")
        self.assertEqual(manifest["kind"], "product")
        self.assertEqual(manifest["version"], "0.1.4")
        self.assertEqual(manifest["category"], "tools")
        self.assertEqual(manifest["api_version"], "soiadeck.plugin/v2")
        self.assertEqual(manifest["host_api"], ">=0.20.0 <1.0.0")
        self.assertEqual(manifest["trust_tier"], "verified-market")
        self.assertEqual(manifest["runtime"], "subprocess")
        self.assertEqual(manifest["memory_limit_mb"], 256)
        self.assertLessEqual(manifest["memory_limit_mb"], 512)
        self.assertEqual(manifest["web_protocol"], 1)
        self.assertEqual(
            manifest["entrypoints"],
            {"backend": "backend/main.py", "web": "web/dist/index.js"},
        )
        self.assertEqual(
            manifest["lifecycle"],
            {"state_model": "soiadeck.plugin-lifecycle/v1", "initial_state": "discovered"},
        )

        for forbidden in FORBIDDEN_TOP_LEVEL_FIELDS:
            self.assertNotIn(forbidden, manifest)
        self.assertEqual(sorted(verify_repo.REQUIRED_MANIFEST_FIELDS - set(manifest)), [])
        self.assertEqual(set(manifest) - set(schema["properties"]), set())

        storage = manifest["storage"]
        self.assertEqual(storage["namespace"], "local-llm")
        self.assertEqual(storage["blob_classes"], ["model-artifact"])
        self.assertFalse(storage.get("databases"))

        expected_provides = [{"capability_id": "model.catalog:read", "contract_version": 1}]
        self.assertEqual(manifest["provides"], expected_provides)
        self.assertEqual(manifest["provides_capabilities"], expected_provides)

        plat_caps = manifest["required_platform_capabilities"]
        self.assertEqual(tuple(cap["capability_id"] for cap in plat_caps), EXPECTED_PLATFORM_CAPS)
        for cap in plat_caps:
            self.assertRegex(cap["capability_id"], verify_repo.CAPABILITY_ID_PATTERN)
            self.assertEqual(cap["contract_version"], 1)

        contribs = {c["contribution_id"]: c for c in manifest["contributions"]}
        self.assertEqual(set(contribs), {"local-llm.health", "local-llm.route", "local-llm.navigation"})
        self.assertEqual(contribs["local-llm.health"]["contribution_type"], "health_card")
        self.assertEqual(contribs["local-llm.route"]["contribution_type"], "route")
        self.assertEqual(contribs["local-llm.navigation"]["contribution_type"], "navigation")

        interfaces = manifest["interfaces"]
        self.assertEqual(len(interfaces), 40)
        gets = [i for i in interfaces if i["method"] == "GET"]
        posts = [i for i in interfaces if i["method"] == "POST"]
        self.assertEqual((len(gets), len(posts)), (22, 18))

        seen_route_ids: set[str] = set()
        seen_method_paths: set[tuple[str, str]] = set()
        for iface in interfaces:
            self.assertEqual(iface.get("ingress"), "local")
            self.assertIsNot(iface.get("remote_access"), True)
            self.assertNotIn(iface["route_id"], seen_route_ids)
            seen_route_ids.add(iface["route_id"])
            key = (iface["method"], iface["path"])
            self.assertNotIn(key, seen_method_paths)
            seen_method_paths.add(key)

        manifest_get = {i["path"] for i in gets if "{" not in i["path"]}
        manifest_post = {i["path"].removeprefix(routes.PREFIX) for i in posts}
        self.assertEqual(manifest_get, set(routes.GET_ROUTES))
        self.assertEqual(manifest_post, set(commands.COMMANDS))
        self.assertEqual([i["path"] for i in gets if "{" in i["path"]], [f"{routes.PREFIX}/operations/{{operation_id}}"])

        validator = _build_manifest_validator(schema, cap_schema)
        if validator is not None:
            errors = [exc.message for exc in validator.iter_errors(manifest)]
            self.assertEqual(errors, [])

    def test_locales_readme_and_release_metadata_alignment(self) -> None:
        manifest = _load_json(PLUGIN_ROOT / "soiadeck-plugin.json")
        readme = (PLUGIN_ROOT / "README.md").read_text(encoding="utf-8")

        supported = manifest["locales"]["supported_locales"]
        self.assertEqual(supported, ["zh-CN", "zh-TW", "en-US", "ja-JP", "de-DE"])
        keysets: dict[str, set[str]] = {}
        for locale in supported:
            rel = manifest["locales"]["resources"][locale]
            doc = _load_json(PLUGIN_ROOT / rel)
            keysets[locale] = set(doc)
            title_key = manifest["display_name_key"]
            desc_key = manifest["description_key"]
            self.assertIsInstance(doc.get(title_key), str)
            self.assertTrue(doc[title_key].strip())
            if locale in manifest["display_name"]:
                self.assertEqual(doc.get(title_key), manifest["display_name"][locale])
            self.assertIsInstance(doc.get(desc_key), str)
            self.assertTrue(doc[desc_key].strip())
        for locale in supported:
            self.assertEqual(keysets[locale], keysets["zh-CN"], locale)

        for token in (
            manifest["plugin_id"],
            manifest["version"],
            manifest["kind"],
            manifest["category"],
            manifest["trust_tier"],
            manifest["runtime"],
            str(manifest["memory_limit_mb"]),
            manifest["host_api"],
            manifest["api_version"],
            manifest["entrypoints"]["backend"],
            manifest["entrypoints"]["web"],
            manifest["storage"]["namespace"],
            manifest["storage"]["blob_classes"][0],
            manifest["lifecycle"]["state_model"],
            manifest["lifecycle"]["initial_state"],
            manifest["display_name_key"],
            manifest["description_key"],
            manifest["display_name"]["zh-CN"],
            manifest["display_name"]["en-US"],
            manifest["summary"]["zh-CN"],
            manifest["summary"]["en-US"],
            "mlx-env",
            "MLX_VENV",
            "/_internal/health",
            "/_internal/local-models/dir-probe",
            "GET http://127.0.0.1:<GATEWAY_PORT>/health",
            "standby",
            "active",
            "released",
            "storage_error",
            *REQUIRED_PLACEHOLDERS,
        ):
            self.assertIn(token, readme, f"Missing {token!r} in README.md")

        for cap in manifest["provides"]:
            self.assertIn(cap["capability_id"], readme)
        for cap in manifest["required_platform_capabilities"]:
            self.assertIn(cap["capability_id"], readme)
        for contrib in manifest["contributions"]:
            self.assertIn(contrib["contribution_id"], readme)
            self.assertIn(contrib["contribution_type"], readme)
            for sub in (contrib.get("payload") or {}).get("sub_routes", []):
                self.assertIn(sub["sub_id"], readme)
        for iface in manifest["interfaces"]:
            self.assertIn(iface["path"], readme)
            self.assertIn(iface["method"], readme)

        meta = _load_json(PLUGIN_ROOT / "release-metadata.json")
        registry = _load_json(REPO_ROOT / "registry.json")
        entry = next(item for item in registry["plugins"] if item["plugin_id"] == "local-llm")
        self.assertEqual(meta["versions"], entry["versions"])
        versions = [v["version"] for v in meta["versions"]]
        self.assertEqual(len(versions), len(set(versions)))
        self.assertEqual(versions, ["0.1.3", "0.1.2", "0.1.1", "0.1.0"])


class TestBackendHygiene(unittest.TestCase):
    def test_backend_ast_pure_stdlib(self) -> None:
        verify_repo = _load_verify_repo()
        errors: list[str] = []
        for py_file in sorted((PLUGIN_ROOT / "backend").rglob("*.py")):
            verify_repo._check_backend_ast(py_file, py_file.relative_to(REPO_ROOT).as_posix(), errors)
        self.assertEqual(errors, [])

    def test_plugin_files_have_no_local_paths_keys_or_leaked_secrets(self) -> None:
        verify_repo = _load_verify_repo()
        for path in sorted(PLUGIN_ROOT.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            rel = path.relative_to(REPO_ROOT).as_posix()
            for marker in verify_repo.PRIVATE_KEY_MARKERS:
                self.assertNotIn(marker, text, rel)
            for pattern in verify_repo.LOCAL_PATH_PATTERNS:
                self.assertIsNone(pattern.search(text), rel)
            self.assertIsNone(POSIX_HOME_PATTERN.search(text), rel)
            self.assertIsNone(TASK_ID_PATTERN.search(text), rel)
            for match in SECRET_TOKEN_PATTERN.finditer(text):
                if "tests" in path.parts and match.group(0) in ALLOWED_SYNTHETIC_SECRETS:
                    continue
                self.fail(f"Potential plaintext secret found in {rel}")


class TestReadOnlyHealthProbeContracts(unittest.TestCase):
    def setUp(self) -> None:
        self._previous_ctx = runtime_context._current
        self._tmp = tempfile.TemporaryDirectory(prefix="local-llm-ro-contract-")
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(self._restore_context)

        self.root = Path(self._tmp.name).resolve()
        self.user_home = self.root / "user-home"
        self.models_dir = self.user_home / "models"
        self.model_logs_dir = self.user_home / "model-logs"
        self.data_dir = self.root / "plugin-data"
        self.config_dir = self.root / "plugin-config"
        self.logs_dir = self.root / "plugin-logs"
        for folder in (self.models_dir, self.model_logs_dir, self.data_dir, self.config_dir, self.logs_dir):
            folder.mkdir(parents=True)

        self.ctx = runtime_context.RuntimeContext(
            {
                "PLUGIN_VERSION": "0.1.4",
                "PLUGIN_DATA_DIR": str(self.data_dir),
                "PLUGIN_CONFIG_DIR": str(self.config_dir),
                "PLUGIN_LOGS_DIR": str(self.logs_dir),
                "PLUGIN_LOCAL_MODELS_CONTEXT": json.dumps(
                    {
                        "schema": "soiadeck.local-models-context/1",
                        "user_home": str(self.user_home),
                        "models_dirs": [str(self.models_dir)],
                        "model_logs_dir": str(self.model_logs_dir),
                        "env": {},
                    }
                ),
            }
        )
        runtime_context.install(self.ctx)

    def _restore_context(self) -> None:
        runtime_context._current = self._previous_ctx

    def _make_stub_app(self, *, role: str = "standby", epoch: int = 0, storage_error: str | None = None):
        gate = WriteGate()
        gate.open()
        cred = GatewayCredential(self.data_dir, gate)
        return SimpleNamespace(
            context=self.ctx,
            lifecycle=SimpleNamespace(
                report=lambda: {
                    "lifecycle": 1,
                    "lifecycle_role": role,
                    "lifecycle_epoch": epoch,
                }
            ),
            gateway=SimpleNamespace(streams=lambda: 0),
            active_work=lambda: [],
            store=SimpleNamespace(startup_error=storage_error),
            gateway_credential=cred,
        )

    def test_internal_health_reports_lifecycle_and_storage_without_writing(self) -> None:
        before = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))
        app_ok = self._make_stub_app(role="standby", epoch=0, storage_error=None)
        body = routes.internal_health(app_ok, Query(""))
        self.assertEqual(
            body,
            {
                "ok": True,
                "status": "ok",
                "plugin_version": "0.1.4",
                "lifecycle": 1,
                "lifecycle_role": "standby",
                "lifecycle_epoch": 0,
                "gateway_streams": 0,
                "active_work": [],
                "storage_error": None,
            },
        )

        app_degraded = self._make_stub_app(role="active", epoch=2, storage_error="schema_too_old")
        degraded = routes.internal_health(app_degraded, Query(""))
        self.assertEqual(degraded["ok"], True)
        self.assertEqual(degraded["lifecycle_role"], "active")
        self.assertEqual(degraded["lifecycle_epoch"], 2)
        self.assertEqual(degraded["storage_error"], "schema_too_old")

        after = sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*"))
        self.assertEqual(after, before)

    def test_internal_dir_probe_is_readonly_and_validates_input(self) -> None:
        sample_model = self.models_dir / "Demo-Model"
        sample_model.mkdir()
        (sample_model / "config.json").write_text('{"model_type": "qwen3"}', encoding="utf-8")
        (sample_model / "model.safetensors").write_bytes(b"\0" * 64)
        missing = self.user_home / "does-not-exist"

        app = self._make_stub_app()
        status, payload = routes.internal_dir_probe(app, {"dirs": ["~/models", str(missing)]})
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["probes"]), 2)
        first, second = payload["probes"]
        self.assertTrue(first["exists"])
        self.assertTrue(first["readable"])
        self.assertEqual(first["count"], 1)
        self.assertIsNone(first["error"])
        self.assertEqual(first["models"][0]["name"], "Demo-Model")
        self.assertFalse(second["exists"])
        self.assertFalse(second["readable"])
        self.assertEqual(second["count"], 0)
        self.assertEqual(second["error"], "not_found")
        self.assertFalse(missing.exists())

        for bad_dirs in ("not-a-list", [123], [str(self.models_dir)] * 33):
            with self.assertRaises(ApiError) as ctx:
                routes.internal_dir_probe(app, {"dirs": bad_dirs})
            self.assertEqual(ctx.exception.code, "request.invalid_body")

    def test_gateway_token_metadata_and_log_reads_are_redacted(self) -> None:
        app = self._make_stub_app()
        app.gateway_credential.ensure()
        raw_token = app.gateway_credential.read()

        info = routes.gateway_token(app, Query(""))
        self.assertEqual(set(info), {"masked", "updated_at", "path_display"})
        self.assertTrue(info["masked"].endswith(raw_token[-4:]))
        self.assertNotIn(raw_token, json.dumps(info))
        self.assertNotIn(str(self.user_home), info["path_display"])

        dummy_sk = "sk" + "-contracttest-" + "0123456789abcdef"
        dummy_hf = "hf" + "_contracttest_" + "0123456789abcdef"
        gateway_log = self.logs_dir / "gateway.log"
        gateway_log.write_text(
            "\n".join(
                [
                    f"2026-12-29T10:00:00 INFO path={self.user_home}/models/demo",
                    f"2026-12-29T10:00:01 WARNING Authorization: Bearer {raw_token}",
                    f"2026-12-29T10:00:02 ERROR key={dummy_sk} hf={dummy_hf} api_key=topsecret",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        outside = self.root / "outside.log"
        outside.write_text("should-not-be-listed\n", encoding="utf-8")
        os.symlink(outside, self.logs_dir / "linked.log")

        listed = log_service.list_logs("")
        names = [row["name"] for row in listed["files"]]
        self.assertEqual(names, ["plugin/gateway.log"])
        self.assertEqual(listed["files"][0]["kind"], "gateway")

        content = log_service.read_log(
            name="plugin/gateway.log", model="", lines=50, level="", since="", grep="", cursor=""
        )
        for secret in (raw_token, dummy_sk, dummy_hf, "topsecret", str(self.user_home)):
            self.assertNotIn(secret, content["content"])
        self.assertNotIn(str(self.user_home), content["path"])

        with self.assertRaises(ApiError) as ctx:
            log_service.read_log(
                name="plugin/../outside.log", model="", lines=50, level="", since="", grep="", cursor=""
            )
        self.assertEqual(ctx.exception.code, "resource.not_found")

    def test_gateway_health_enforces_source_and_bearer_and_returns_fingerprints(self) -> None:
        gate = WriteGate()
        gate.open()
        cred = GatewayCredential(self.data_dir, gate)
        cred.ensure()
        token = cred.read()

        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(8)
        server = GatewayServer(
            listener,
            credential=cred,
            upstream=_StubUpstream(19001),
            admission=_StubAdmission(),
            on_streams=lambda _count: None,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def cleanup() -> None:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(cleanup)

        def call(headers: dict[str, str]) -> tuple[int, dict]:
            conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
            try:
                conn.request("GET", "/health", headers=headers)
                resp = conn.getresponse()
                data = json.loads(resp.read().decode("utf-8"))
                return resp.status, data
            finally:
                conn.close()

        status, body = call({"Host": "evil.example:80"})
        self.assertEqual((status, body["error"]["code"]), (403, "request.invalid_source"))

        status, body = call({"Host": f"127.0.0.1:{server.port}", "Origin": "http://evil.example"})
        self.assertEqual((status, body["error"]["code"]), (403, "request.invalid_source"))

        status, body = call({"Host": f"127.0.0.1:{server.port}"})
        self.assertEqual((status, body["error"]["code"]), (401, "auth.gateway_token_required"))

        status, body = call({"Host": f"127.0.0.1:{server.port}", "Authorization": f"Bearer {token}"})
        self.assertEqual(status, 200)
        self.assertEqual(body["ok"], True)
        self.assertEqual(body["boundary"], BOUNDARY)
        self.assertEqual(body["scan_ports"], [19001])
        self.assertEqual(body["scan_source"], "models.json")
        self.assertEqual(body["alive"], {"19001": ["stub-model"]})
        self.assertEqual(body["model_count"], 1)
        self.assertNotIn(token, json.dumps(body))
        self.assertTrue(cred.is_ours(body))
        self.assertFalse(cred.is_ours({**body, "instance": "0" * 24}))
        self.assertFalse(cred.is_ours({k: v for k, v in body.items() if k != "data_root_fingerprint"}))


if __name__ == "__main__":
    unittest.main()
