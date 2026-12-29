"""Regression tests for truthful model startup, compatibility checks, and port conflicts."""

from __future__ import annotations

import http.server
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.adapters import discover  # noqa: E402
from backend.adapters.process_ledger import OwnedProcess  # noqa: E402
from backend.domain.model_compatibility import assess_compatibility  # noqa: E402
from backend.host import model_launcher  # noqa: E402
from backend.runtime_context import RuntimeContext, install  # noqa: E402
from harness import Machine, ModelCase, free_port, process_alive, wait_until  # noqa: E402

LAZY_FAIL_SERVER = r'''
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, sys

args = dict(zip(sys.argv[1:], sys.argv[2:]))
model = args["--model"]
port = int(args["--port"])
print("Starting httpd at 127.0.0.1 on port", port, "api_key=sk-abcdefghijklmnopqrstuvwxyz0123456789", flush=True)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return
    def do_GET(self):
        raw = json.dumps({"data": [{"id": model}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_POST(self):
        print("ValueError: Model type qwen3_asr not supported.", flush=True)
        raw = json.dumps({"error": "ValueError: Model type qwen3_asr not supported."}).encode()
        self.send_response(500)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
'''

UNCAUGHT_DO_POST_SERVER = r'''
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, sys

args = dict(zip(sys.argv[1:], sys.argv[2:]))
model = args["--model"]
port = int(args["--port"])
print("Starting httpd at 127.0.0.1 on port", port, "api_key=sk-abcdefghijklmnopqrstuvwxyz0123456789", flush=True)

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return
    def do_GET(self):
        raw = json.dumps({"data": [{"id": model}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_POST(self):
        _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        raise ValueError("Model type qwen3_asr not supported.")

ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
'''

SILENT_DROP_SERVER = r'''
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, sys

args = dict(zip(sys.argv[1:], sys.argv[2:]))
model = args["--model"]
port = int(args["--port"])

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return
    def do_GET(self):
        raw = json.dumps({"data": [{"id": model}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_POST(self):
        self.connection.close()

ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
'''

TRANSIENT_AND_SLOW_SERVER = r'''
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, os, sys, time
from pathlib import Path

args = dict(zip(sys.argv[1:], sys.argv[2:]))
model = args["--model"]
port = int(args["--port"])
folder = Path(model)
behaviour = json.loads((folder / "behaviour.json").read_text()) if (folder / "behaviour.json").exists() else {}
state = {"posts": 0}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        return
    def do_GET(self):
        raw = json.dumps({"data": [{"id": model}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)
    def do_POST(self):
        _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        state["posts"] += 1
        transient = int(behaviour.get("transient_503", 0))
        if state["posts"] <= transient:
            raw = json.dumps({"error": "Model is still loading"}).encode()
            self.send_response(503)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        delay = float(behaviour.get("post_delay_s", 0))
        if delay > 0:
            time.sleep(delay)
        raw = json.dumps({
            "choices": [{"message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
            "usage": {"completion_tokens": 1},
        }).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
'''


def _install_script(machine: Machine, script: str) -> Path:
    prog = machine.install_engine()
    prog.write_text(f"#!{sys.executable}\n{script}", encoding="utf-8")
    prog.chmod(0o755)
    return prog


class StartReadiness(ModelCase):
    def test_lazy_load_failure_fails_fast_redacts_and_reclaims_process(self):
        _install_script(self.machine, LAZY_FAIL_SERVER)
        # Use a supported model_type in config.json so this specifically exercises server lazy-load failure.
        self.machine.add_model("LazyBroken", {"model_type": "qwen3", "num_hidden_layers": 24})
        plugin = self.machine.start()
        plugin.rescanned_models()

        t0 = time.monotonic()
        done = plugin.finished(plugin.post("/models/start", {"config": "LazyBroken"}))
        elapsed = time.monotonic() - t0

        self.assertLess(elapsed, 20.0, f"fatal load error should fail fast, took {elapsed:.1f}s")
        self.assertEqual((done["state"], done["error"]["code"]), ("failed", "provider.model.start_failed"), done)
        details = done["error"]["details"]
        self.assertIn("qwen3_asr not supported", details.get("detail", ""))
        self.assertTrue(details.get("log_file", "").endswith("serve_LazyBroken.log"))
        self.assertIn("qwen3_asr not supported", done["result"]["output"])
        self.assertNotIn("sk-abcdef", json.dumps(done))
        self.assertEqual(done["result"]["not_stopped"], [])
        self.assertEqual(self.owned(), [])
        self.assertEqual(self.machine.model_processes(), [])
        row = self.rows(plugin)["LazyBroken"]
        self.assertEqual(row["state"], "stopped")
        self.assertIsNone(row["running"])

    def test_transient_503_retries_and_slow_lazy_load_exceeding_2s_succeeds(self):
        _install_script(self.machine, TRANSIENT_AND_SLOW_SERVER)
        self.machine.add_model("SlowWarm", {"model_type": "qwen3", "num_hidden_layers": 24})
        (self.machine.models / "SlowWarm/behaviour.json").write_text(
            json.dumps({"transient_503": 1, "post_delay_s": 2.6}),
            encoding="utf-8",
        )
        plugin = self.machine.start()
        plugin.rescanned_models()
        done = plugin.finished(plugin.post("/models/start", {"config": "SlowWarm"}), timeout=30.0)
        self.assertEqual(done["state"], "succeeded", done)
        self.assertEqual(self.rows(plugin)["SlowWarm"]["state"], "running")

    def test_probe_ready_returns_abandoned_promptly_during_blocked_completion(self):
        _install_script(self.machine, TRANSIENT_AND_SLOW_SERVER)
        folder = self.machine.add_model("Blocked", {"model_type": "qwen3", "num_hidden_layers": 24})
        (folder / "behaviour.json").write_text(json.dumps({"post_delay_s": 30.0}), encoding="utf-8")
        port = free_port()
        pid = self.machine.launch("--model", str(folder), "--port", str(port))
        owned = OwnedProcess(
            name="Blocked",
            role="model",
            port=port,
            recorded_at=int(time.time()),
            argv_tail_sha256="0" * 64,
            argv_tail_length=0,
            pid=pid,
            started_at=int(time.time()),
        )
        abandoned = threading.Event()
        timer = threading.Timer(0.6, abandoned.set)
        timer.start()
        try:
            t0 = time.monotonic()
            outcome, _detail = model_launcher.probe_ready(owned, abandoned, timeout_s=60.0, model_id=str(folder))
            elapsed = time.monotonic() - t0
            self.assertEqual(outcome, "abandoned")
            self.assertLess(elapsed, 3.0)
        finally:
            timer.cancel()

    def test_normal_model_starts_and_answers_a_real_test_request(self):
        plugin = self.ready("Normal")
        done = plugin.finished(plugin.post("/models/start", {"config": "Normal"}))
        self.assertEqual(done["state"], "succeeded", done)
        self.assertEqual(done["result"]["port"], self.rows(plugin)["Normal"]["port"])
        test_done = plugin.finished(plugin.post("/models/test", {"config": "Normal"}))
        self.assertEqual(test_done["state"], "succeeded", test_done)
        self.assertTrue(test_done["result"]["ok"], test_done)
        self.assertEqual(test_done["result"]["reply_excerpt"], "hello")

    def test_start_exposes_loading_state_and_active_operation_before_ready(self):
        _install_script(self.machine, TRANSIENT_AND_SLOW_SERVER)
        self.machine.add_model("SlowState", {"model_type": "qwen3", "num_hidden_layers": 24})
        (self.machine.models / "SlowState/behaviour.json").write_text(
            json.dumps({"post_delay_s": 2.5}),
            encoding="utf-8",
        )
        plugin = self.machine.start()
        plugin.rescanned_models()

        status, accepted = plugin.post("/models/start", {"config": "SlowState"})
        self.assertEqual(status, 202, accepted)
        op_id = accepted["operation_id"]

        list_status, list_body = plugin.get("/models")
        self.assertEqual(list_status, 200, list_body)
        listed_row = next(row for row in list_body["models"] if row["name"] == "SlowState")
        self.assertEqual(listed_row["state"], "loading", listed_row)
        self.assertIsNotNone(listed_row.get("active_operation"), listed_row)
        self.assertEqual(listed_row["active_operation"]["operation_id"], op_id)
        self.assertEqual(listed_row["active_operation"]["kind"], "model_start")

        detail_status, detail_body = plugin.get("/models/detail?name=SlowState")
        self.assertEqual(detail_status, 200, detail_body)
        self.assertEqual(detail_body["state"], "loading", detail_body)
        self.assertIsNotNone(detail_body.get("active_operation"), detail_body)
        self.assertEqual(detail_body["active_operation"]["operation_id"], op_id)

        done = plugin.finished((status, accepted), timeout=30.0)
        self.assertEqual(done["state"], "succeeded", done)
        settled_row = self.rows(plugin)["SlowState"]
        self.assertEqual(settled_row["state"], "running", settled_row)
        self.assertIsNone(settled_row.get("active_operation"), settled_row)

    def test_uncaught_do_post_exception_fails_fast_and_reclaims_process(self):
        _install_script(self.machine, UNCAUGHT_DO_POST_SERVER)
        self.machine.add_model("UncaughtBroken", {"model_type": "qwen3", "num_hidden_layers": 24})
        plugin = self.machine.start()
        plugin.rescanned_models()

        t0 = time.monotonic()
        done = plugin.finished(plugin.post("/models/start", {"config": "UncaughtBroken"}))
        elapsed = time.monotonic() - t0

        self.assertLess(elapsed, 20.0, f"uncaught do_POST exception should fail fast, took {elapsed:.1f}s")
        self.assertEqual((done["state"], done["error"]["code"]), ("failed", "provider.model.start_failed"), done)
        details = done["error"]["details"]
        self.assertIn("qwen3_asr not supported", details.get("detail", ""))
        self.assertNotIn("sk-abcdef", json.dumps(done))
        self.assertEqual(done["result"]["not_stopped"], [])
        self.assertEqual(self.owned(), [])
        self.assertEqual(self.machine.model_processes(), [])
        row = self.rows(plugin)["UncaughtBroken"]
        self.assertEqual(row["state"], "stopped")
        self.assertIsNone(row["running"])

    def test_repeated_silent_disconnect_fails_fast(self):
        prog = _install_script(self.machine, SILENT_DROP_SERVER)
        folder = self.machine.add_model("SilentDrop", {"model_type": "qwen3", "num_hidden_layers": 24})
        port = free_port()
        pid = self.machine.launch("--model", str(folder), "--port", str(port), program=prog)
        owned = OwnedProcess(
            name="SilentDrop",
            role="model",
            port=port,
            recorded_at=int(time.time()),
            argv_tail_sha256="0" * 64,
            argv_tail_length=0,
            pid=pid,
            started_at=int(time.time()),
        )
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "serve_SilentDrop.log"
            log_path.write_text("worker started\n", encoding="utf-8")
            t0 = time.monotonic()
            outcome, detail = model_launcher.probe_ready(
                owned,
                threading.Event(),
                timeout_s=60.0,
                model_id=str(folder),
                log_path=log_path,
            )
            elapsed = time.monotonic() - t0
        self.assertEqual(outcome, "failed")
        self.assertTrue(detail)
        self.assertLess(elapsed, 10.0, f"silent disconnect should fail fast, took {elapsed:.1f}s")

    def test_probe_does_not_follow_redirects(self):
        hits: list[tuple[str, str]] = []
        redirect_paths = {"/v1/chat/completions"}

        class RedirectHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                return

            def do_GET(self):
                hits.append(("GET", self.path))
                if self.path in redirect_paths:
                    self.send_response(302)
                    self.send_header("Location", f"http://127.0.0.1:{server.server_port}/secret-target")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                raw = json.dumps({"data": [{"id": "m"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                hits.append(("POST", self.path))
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{server.server_port}/secret-target")
                self.send_header("Content-Length", "0")
                self.end_headers()

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_port
            kind, detail = model_launcher._probe_completion(port, "m", 2.0)
            self.assertEqual((kind, detail), ("failed", "Unexpected redirect HTTP 302"))
            self.assertNotIn(("GET", "/secret-target"), hits)

            redirect_paths.add("/v1/models")
            kind_m, detail_m = model_launcher._probe_models_list(port, 2.0)
            self.assertEqual((kind_m, detail_m), ("failed", "Unexpected redirect HTTP 302"))

            redirect_paths.add("/v1/models/status")
            kind_s, detail_s = model_launcher._probe_shared_status(port, 2.0)
            self.assertEqual((kind_s, detail_s), ("failed", "Unexpected redirect HTTP 302"))

            self.assertFalse(any(path == "/secret-target" for _method, path in hits), hits)
        finally:
            server.shutdown()
            server.server_close()


class Compatibility(ModelCase):
    def test_unsupported_asr_and_whisper_models_are_flagged_and_refused_before_start(self):
        plugin = self.machine.start()
        self.machine.install_engine()
        self.machine.add_model("Qwen3-ASR-1.7B-bf16", {"model_type": "qwen3_asr", "num_hidden_layers": 24})
        self.machine.add_model("Whisper-Tiny", {"model_type": "whisper", "num_hidden_layers": 24})
        listed = plugin.rescanned_models()
        rows = {row["name"]: row for row in listed["models"]}

        for name in ("Qwen3-ASR-1.7B-bf16", "Whisper-Tiny"):
            row = rows[name]
            self.assertFalse(row["runnable"], row)
            self.assertEqual(row["unsupported_reason_code"], "model.unsupported_asr_tts", row)
            self.assertIn("mlx-audio", row["suggested_engines"], row)
            self.assertTrue(row["unsupported_reason"], row)
            details = self.refused(plugin.post("/models/start", {"config": name}), 409, "model.unsupported_asr_tts")
            self.assertIn("mlx-audio", details["suggested_engines"])

        self.assertEqual(self.owned(), [])
        self.assertEqual(self.machine.model_processes(), [])
        self.assertEqual(plugin.get("/operations")[1]["count"], 0)

    def test_installed_mlx_lm_probe_uses_filesystem_only_and_respects_remapping(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = Path(tmp) / "venv"
            pkg = venv / "lib/python3.12/site-packages/mlx_lm"
            (pkg / "models").mkdir(parents=True)
            (pkg / "models/llama.py").write_text("", encoding="utf-8")
            (pkg / "models/qwen3.py").write_text("", encoding="utf-8")
            (pkg / "utils.py").write_text(
                'MODEL_REMAPPING = {"mistral": "llama", "custom_alias": "qwen3"}\n',
                encoding="utf-8",
            )
            self.assertTrue(assess_compatibility(model_type="qwen3", engine="mlx_lm", mlx_venv=str(venv))["runnable"])
            self.assertTrue(assess_compatibility(model_type="mistral", engine="mlx_lm", mlx_venv=str(venv))["runnable"])
            bad = assess_compatibility(model_type="unknown_future_arch", engine="mlx_lm", mlx_venv=str(venv))
            self.assertFalse(bad["runnable"])
            self.assertEqual(bad["unsupported_reason_code"], "model.unsupported_model_type")
            # Models carrying custom code bypass the static built-in list.
            self.assertTrue(
                assess_compatibility(
                    model_type="unknown_future_arch",
                    engine="mlx_lm",
                    custom_code_detected=True,
                    mlx_venv=str(venv),
                )["runnable"]
            )

    def test_installed_mlx_lm_probe_recognizes_subpackage_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv = Path(tmp) / "venv"
            pkg = venv / "lib/python3.12/site-packages/mlx_lm"
            (pkg / "models/qwen3_next").mkdir(parents=True)
            (pkg / "models/qwen3_next/__init__.py").write_text("", encoding="utf-8")
            (pkg / "models/not_a_pkg").mkdir(parents=True)
            (pkg / "models/not_a_pkg/README.txt").write_text("", encoding="utf-8")
            (pkg / "utils.py").write_text("MODEL_REMAPPING = {}\n", encoding="utf-8")

            self.assertTrue(
                assess_compatibility(model_type="qwen3_next", engine="mlx_lm", mlx_venv=str(venv))["runnable"]
            )
            bad = assess_compatibility(model_type="not_a_pkg", engine="mlx_lm", mlx_venv=str(venv))
            self.assertFalse(bad["runnable"])
            self.assertEqual(bad["unsupported_reason_code"], "model.unsupported_model_type")

    def test_discover_forwards_custom_code_detected_to_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            venv = root / "venv"
            pkg = venv / "lib/python3.12/site-packages/mlx_lm"
            (pkg / "models").mkdir(parents=True)
            (pkg / "models/llama.py").write_text("", encoding="utf-8")
            (pkg / "utils.py").write_text("MODEL_REMAPPING = {}\n", encoding="utf-8")

            models_dir = root / "models"
            custom = models_dir / "CustomArch"
            custom.mkdir(parents=True)
            (custom / "model.safetensors").write_bytes(b"")
            (custom / "config.json").write_text(
                json.dumps({"model_type": "unknown_custom_arch", "model_file": "own.py", "num_hidden_layers": 24}),
                encoding="utf-8",
            )
            (custom / "own.py").write_text("# custom\n", encoding="utf-8")

            plain = models_dir / "PlainUnknown"
            plain.mkdir(parents=True)
            (plain / "model.safetensors").write_bytes(b"")
            (plain / "config.json").write_text(
                json.dumps({"model_type": "unknown_plain_arch", "num_hidden_layers": 24}),
                encoding="utf-8",
            )

            install(RuntimeContext({
                "PATH": "/usr/bin:/bin",
                "PLUGIN_DATA_DIR": str(root / "data"),
                "PLUGIN_LOCAL_MODELS_CONTEXT": json.dumps({
                    "user_home": str(root),
                    "models_base_port": free_port(),
                    "gateway_port": free_port(),
                    "models_dirs": [str(models_dir)],
                    "env": {"MLX_VENV": str(venv)},
                }),
            }))

            scanned = discover.scan(models_dir)
            by_name = {row["name"]: row for row in scanned}
            self.assertTrue(by_name["CustomArch"]["custom_code_detected"])
            self.assertFalse(by_name["PlainUnknown"]["custom_code_detected"])

            configs, _skipped = discover.build_configs(scanned)
            cfg_by_name = {row["config"]: row for row in configs}
            self.assertNotIn("runnable", cfg_by_name["CustomArch"])
            self.assertFalse(cfg_by_name["PlainUnknown"]["runnable"])
            self.assertEqual(cfg_by_name["PlainUnknown"]["unsupported_reason_code"], "model.unsupported_model_type")


class PortConflicts(ModelCase):
    def test_discover_deduplicates_non_shared_duplicate_ports_and_skips_reserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reserved = free_port()
            gateway = free_port()
            base = free_port()
            install(RuntimeContext({
                "PATH": "/usr/bin:/bin",
                "PLUGIN_DATA_DIR": str(root / "data"),
                "PLUGIN_PROTECTED_PORTS": str(reserved),
                "PLUGIN_LOCAL_MODELS_CONTEXT": json.dumps({
                    "user_home": str(root),
                    "models_base_port": base,
                    "gateway_port": gateway,
                    "models_dirs": [str(root / "models")],
                }),
            }))
            models = [
                {"name": "ModelA", "path": str(root / "models/ModelA"), "kind": "mlx", "layers": 24, "size_gb": 1.0, "supports_thinking": False},
                {"name": "ModelB", "path": str(root / "models/ModelB"), "kind": "mlx", "layers": 24, "size_gb": 1.0, "supports_thinking": False},
                {"name": "ModelC", "path": str(root / "models/ModelC"), "kind": "mlx", "layers": 24, "size_gb": 1.0, "supports_thinking": False},
            ]
            dup = base + 5
            existing = {"ModelA": dup, "ModelB": dup, "ModelC": reserved}
            configs, _skipped = discover.build_configs(models, existing)
            by_name = {row["config"]: row["port"] for row in configs}
            self.assertEqual(by_name["ModelA"], dup)
            self.assertNotEqual(by_name["ModelB"], dup)
            self.assertNotIn(reserved, by_name.values())
            self.assertNotIn(gateway, by_name.values())
            self.assertEqual(len(set(by_name.values())), 3)

    def test_manual_port_conflict_reports_owner_and_supports_reassign_or_stop(self):
        reserved = free_port()
        self.machine.install_engine()
        self.machine.add_model("ModelA")
        self.machine.add_model("ModelB")
        plugin = self.machine.start(PLUGIN_PROTECTED_PORTS=str(reserved))
        plugin.rescanned_models()
        first_done = plugin.finished(plugin.post("/models/start", {"config": "ModelA"}))
        self.assertEqual(first_done["state"], "succeeded", first_done)
        pid_a = self.seen("ModelA")["pid"]
        port_a = self.rows(plugin)["ModelA"]["port"]

        self.edit_configuration("ModelB", port=port_a, cmd="")
        details = self.refused(plugin.post("/models/start", {"config": "ModelB"}), 409, "shared_service")
        self.assertEqual(details["conflict_kind"], "port_conflict")
        self.assertTrue(details["can_reassign_port"])
        self.assertEqual(details["port"], port_a)
        self.assertEqual([item["name"] for item in details["other_models"]], ["ModelA"])
        self.assertTrue(process_alive(pid_a))

        # Reassigning moves ModelB onto a fresh port and leaves ModelA running untouched.
        moved = plugin.finished(plugin.post("/models/start", {"config": "ModelB", "reassign_port": True}))
        self.assertEqual(moved["state"], "succeeded", moved)
        port_b = moved["result"]["port"]
        self.assertEqual(moved["result"]["reassigned_from_port"], port_a)
        self.assertNotEqual(port_b, port_a)
        self.assertNotEqual(port_b, reserved)
        self.assertNotEqual(port_b, self.machine.context["gateway_port"])
        self.assertTrue(process_alive(pid_a))
        self.assertEqual(self.rows(plugin)["ModelA"]["state"], "running")
        self.assertEqual(self.rows(plugin)["ModelB"]["state"], "running")

        conf = json.loads((self.machine.plugin / "config/models.json").read_text(encoding="utf-8"))
        row_b = next(item for item in conf["configs"] if item["config"] == "ModelB")
        self.assertEqual(row_b["port"], port_b)
        self.assertIn(f"--port {port_b}", row_b["cmd"])

        # Stop-and-start path with explicit acknowledgment stops ModelA and keeps ModelB.
        self.edit_configuration("ModelB", port=port_a, cmd="")
        replaced = plugin.finished(plugin.post("/models/start", {"config": "ModelB", "acknowledged_models": ["ModelA"]}))
        self.assertEqual((replaced["state"], replaced["result"]["stopped_models"]), ("succeeded", ["ModelA"]), replaced)
        self.assertTrue(wait_until(lambda: not process_alive(pid_a)))
        self.assertEqual(self.rows(plugin)["ModelB"]["state"], "running")

    def test_reassign_port_never_bypasses_trust_remote_code_guard(self):
        self.machine.install_engine()
        self.machine.add_model("SafeA", {"model_type": "qwen3", "num_hidden_layers": 24})
        custom = self.machine.add_model("CustomB", {"model_type": "qwen3", "num_hidden_layers": 24, "model_file": "own.py"})
        (custom / "own.py").write_text("raise SystemExit(99)\n", encoding="utf-8")
        plugin = self.machine.start()
        plugin.rescanned_models()

        self.assertEqual(plugin.finished(plugin.post("/models/start", {"config": "SafeA"}))["state"], "succeeded")
        port_a = self.rows(plugin)["SafeA"]["port"]
        self.edit_configuration("CustomB", port=port_a, cmd="")

        self.refused(
            plugin.post("/models/start", {"config": "CustomB", "reassign_port": True}),
            409,
            "security.trust_remote_code_not_authorized",
        )
        conf = json.loads((self.machine.plugin / "config/models.json").read_text(encoding="utf-8"))
        row_b = next(item for item in conf["configs"] if item["config"] == "CustomB")
        self.assertEqual(row_b["port"], port_a)

    def test_reassign_port_does_not_override_foreign_listener(self):
        plugin = self.ready("Alpha")
        port = self.rows(plugin)["Alpha"]["port"]
        path = str(self.machine.models / "Alpha")
        stranger = self.machine.launch("--model", path, "--port", str(port))
        self.assertTrue(wait_until(lambda: self.rows(plugin)["Alpha"]["state"] == "running"))
        details = self.refused(
            plugin.post("/models/start", {"config": "Alpha", "reassign_port": True}), 409, "port_occupied"
        )
        self.assertEqual((details["port"], details["pids"]), (port, [stranger]))
        self.assertTrue(process_alive(stranger))


class StartUiContracts(unittest.TestCase):
    def test_five_locales_cover_new_start_truthful_keys(self):
        root = Path(__file__).resolve().parent.parent / "web/src/i18n/domains"
        expected = {
            "models": (
                "local-llm.models.act.started",
                "local-llm.models.act.started-reassigned",
                "local-llm.models.act.stopped",
                "local-llm.models.action.reassign-port-start",
                "local-llm.models.action.stop-and-start",
                "local-llm.models.row.unsupported",
            ),
            "model-detail": (
                "local-llm.model-detail.msg.started",
                "local-llm.model-detail.msg.started-reassigned",
                "local-llm.model-detail.msg.stopped",
            ),
            "sentences": (
                "local-llm.sentence.model.unsupported_asr_tts",
                "local-llm.sentence.model.unsupported_model_type",
                "local-llm.sentence.model.unsupported_non_chat",
                "local-llm.sentence.port_conflict",
                "local-llm.sentence.service.port_conflict_choice",
            ),
        }
        for domain, required_keys in expected.items():
            keysets = {}
            for locale in ("zh-CN", "en-US", "zh-TW", "ja-JP", "de-DE"):
                doc = json.loads((root / domain / f"{locale}.json").read_text(encoding="utf-8"))
                messages = doc.get("messages", {})
                keysets[locale] = set(messages.keys())
                for key in required_keys:
                    self.assertIn(key, messages, f"{domain}/{locale} missing {key}")
                    self.assertTrue(str(messages[key]).strip(), f"{domain}/{locale} blank {key}")
            for locale, ks in keysets.items():
                self.assertEqual(ks, keysets["zh-CN"], f"{domain} keys differ for {locale}")

    def test_ui_no_longer_falls_back_to_generic_done_and_exposes_logs_entry(self):
        web_src = Path(__file__).resolve().parent.parent / "web/src"
        models_actions = (web_src / "pages/Models/useModelsActions.ts").read_text(encoding="utf-8")
        self.assertNotIn("local-llm.models.act.done", models_actions)
        self.assertIn("local-llm.models.act.started", models_actions)
        self.assertIn("logModel", models_actions)

        detail_actions = (web_src / "pages/ModelDetail/use-model-detail.ts").read_text(encoding="utf-8")
        self.assertNotIn("local-llm.model-detail.msg.done", detail_actions)
        self.assertIn("local-llm.model-detail.msg.started", detail_actions)
        self.assertIn("logModel", detail_actions)

        extras = (web_src / "pages/Models/ModelRowExtras.tsx").read_text(encoding="utf-8")
        self.assertIn("models-message-logs", extras)
        self.assertIn("models-unsupported-badge", extras)

        row = (web_src / "pages/Models/ModelRow.tsx").read_text(encoding="utf-8")
        self.assertIn("models-confirm-reassign-port", row)
        self.assertIn("reassignPort: true", row)

        detail = (web_src / "pages/ModelDetail/ModelDetail.tsx").read_text(encoding="utf-8")
        self.assertIn("model-detail-message-logs", detail)
        self.assertIn("model-detail-message-retry", detail)
        self.assertIn("model-detail-confirm-reassign-port", detail)
        self.assertIn("model-detail-unsupported-banner", detail)
        self.assertIn("ModelDetailLaunchParamsCard", detail)

    def test_five_locales_cover_transition_and_launch_param_keys(self):
        root = Path(__file__).resolve().parent.parent / "web/src/i18n/domains"
        expected = {
            "models": (
                "local-llm.models.state.starting",
                "local-llm.models.state.stopping",
                "local-llm.models.state.start-failed",
                "local-llm.models.action.starting",
                "local-llm.models.action.stopping",
                "local-llm.models.action.loading",
                "local-llm.models.action.testing",
                "local-llm.models.act.queued",
                "local-llm.models.act.loading-elapsed",
                "local-llm.models.act.stopping-elapsed",
                "local-llm.models.col.model",
                "local-llm.models.col.size",
                "local-llm.models.col.format-engine",
                "local-llm.models.col.throughput-usage",
                "local-llm.models.col.state",
                "local-llm.models.summary-card.memory.loading-over",
            ),
            "model-detail": (
                "local-llm.model-detail.state.starting",
                "local-llm.model-detail.state.stopping",
                "local-llm.model-detail.state.start-failed",
                "local-llm.model-detail.action.loading",
                "local-llm.model-detail.msg.queued",
                "local-llm.model-detail.msg.loading-elapsed",
                "local-llm.model-detail.msg.stopping-elapsed",
                "local-llm.model-detail.launch-params.title",
                "local-llm.model-detail.launch-params.readonly-badge",
                "local-llm.model-detail.launch-params.disk-cache",
                "local-llm.model-detail.launch-params.max-ctx",
                "local-llm.model-detail.launch-params.more",
                "local-llm.model-detail.launch-params.less",
            ),
        }
        for domain, required_keys in expected.items():
            keysets = {}
            for locale in ("zh-CN", "en-US", "zh-TW", "ja-JP", "de-DE"):
                doc = json.loads((root / domain / f"{locale}.json").read_text(encoding="utf-8"))
                messages = doc.get("messages", {})
                keysets[locale] = set(messages.keys())
                for key in required_keys:
                    self.assertIn(key, messages, f"{domain}/{locale} missing {key}")
                    self.assertTrue(str(messages[key]).strip(), f"{domain}/{locale} blank {key}")
            for locale, ks in keysets.items():
                self.assertEqual(ks, keysets["zh-CN"], f"{domain} keys differ for {locale}")

    def test_model_lifecycle_state_machine_transitions_via_node(self):
        ts_path = Path(__file__).resolve().parent.parent / "web/src/lib/model-lifecycle.ts"
        script = r"""
import assert from "node:assert/strict";
import fs from "node:fs";
import { stripTypeScriptTypes } from "node:module";

const tsPath = process.argv[1];
const source = fs.readFileSync(tsPath, "utf8");
const js = stripTypeScriptTypes(source);
const mod = await import("data:text/javascript;base64," + Buffer.from(js).toString("base64"));

// Start: stopped -> optimistic starting -> accepted queued -> loading -> running
let entry = mod.createOptimisticEntry("m1", "Model One", "start", 1000);
assert.equal(entry.phase, "starting");
assert.equal(mod.isAnyModelBusy(entry, "stopped", null), true);
assert.equal(mod.isStartTransitionActive(entry, "stopped", null), true);
assert.equal(mod.resolveEffectiveModelState("stopped", null, entry), "starting");
assert.equal(mod.formatElapsedSeconds(entry.startedAt, 5500), 4);

entry = mod.transitionOnAccepted(entry, "op_1", "queued");
assert.equal(entry.phase, "queued");
assert.equal(entry.operationId, "op_1");
assert.equal(mod.resolveEffectiveModelState("stopped", null, entry), "starting");

entry = mod.transitionOnPoll(entry, "running");
assert.equal(entry.phase, "loading");
assert.equal(mod.resolveEffectiveModelState("stopped", null, entry), "loading");

entry = mod.transitionOnSuccess(entry, 9000, { port: 8081 });
assert.equal(entry.phase, "succeeded");
assert.equal(mod.isAnyModelBusy(entry, "running", null), false);
assert.equal(mod.resolveEffectiveModelState("running", null, entry), "running");

// Start failure -> shows failed with logModel -> retry clears failure and re-enters starting
let failed = mod.createOptimisticEntry("m2", "Model Two", "start", 2000);
failed = mod.transitionOnFailure(failed, 4500, "Model load failed", "provider.model.start_failed");
assert.equal(failed.phase, "failed");
assert.equal(failed.logModel, "Model Two");
assert.equal(mod.isStartFailedState(failed, "stopped", null), true);
assert.equal(mod.isStartFailedState(failed, "running", null), false);

const retried = mod.createOptimisticEntry("m2", "Model Two", "start", 5000);
assert.equal(retried.errorMessage, null);
assert.equal(mod.isStartFailedState(retried, "stopped", null), false);
assert.equal(mod.resolveEffectiveModelState("stopped", null, retried), "starting");

// Stop: running -> optimistic stopping -> succeeded -> stopped
let stopping = mod.createOptimisticEntry("m1", "Model One", "stop", 10000);
assert.equal(stopping.phase, "stopping");
assert.equal(mod.isStopTransitionActive(stopping, null), true);
assert.equal(mod.resolveEffectiveModelState("running", null, stopping), "stopping");
stopping = mod.transitionOnSuccess(stopping, 12000);
assert.equal(mod.isAnyModelBusy(stopping, "stopped", null), false);
assert.equal(mod.resolveEffectiveModelState("stopped", null, stopping), "stopped");

// Hydration from backend active_operation survives refresh, ignores stale payload after terminal
const serverStart = { operation_id: "op_9", kind: "model_start", state: "running", started_at: 20 };
const hydrated = mod.mergeServerActiveOperation(undefined, serverStart, "m3", "Model Three", 25000);
assert.equal(hydrated.phase, "loading");
assert.equal(hydrated.startedAt, 20000);
assert.equal(mod.resolveEffectiveModelState("stopped", serverStart, hydrated), "loading");

const staleAfterFail = mod.mergeServerActiveOperation(
  mod.transitionOnFailure(hydrated, 30000, "boom", "provider.model.start_failed"),
  serverStart,
  "m3",
  "Model Three",
  31000,
);
assert.equal(staleAfterFail.phase, "failed");

console.log("LIFECYCLE_STATE_MACHINE_OK");
"""
        done = subprocess.run(
            ["node", "--input-type=module", "-e", script, str(ts_path)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(done.returncode, 0, f"stdout:\n{done.stdout}\nstderr:\n{done.stderr}")
        self.assertIn("LIFECYCLE_STATE_MACHINE_OK", done.stdout)

    def test_frontend_wires_shared_operation_store_and_post_action_fresh_read(self):
        web_src = Path(__file__).resolve().parent.parent / "web/src"
        store = (web_src / "state/store.ts").read_text(encoding="utf-8")
        self.assertIn("refreshModelsAfterAction", store)

        models_actions = (web_src / "pages/Models/useModelsActions.ts").read_text(encoding="utf-8")
        self.assertIn("beginOptimisticModelOp", models_actions)
        self.assertIn("waitForModelOperation", models_actions)
        self.assertIn("hydrateActiveModelOperations", models_actions)
        self.assertIn("refreshModelsAfterAction", models_actions)
        self.assertNotIn("refreshModels(true)", models_actions)

        detail_actions = (web_src / "pages/ModelDetail/use-model-detail.ts").read_text(encoding="utf-8")
        self.assertIn("beginOptimisticModelOp", detail_actions)
        self.assertIn("waitForModelOperation", detail_actions)
        self.assertIn("hydrateActiveModelOperations", detail_actions)
        self.assertIn("refreshModelsAfterAction", detail_actions)

        row_extras = (web_src / "pages/Models/ModelRowExtras.tsx").read_text(encoding="utf-8")
        self.assertIn("models-action-starting", row_extras)
        self.assertIn("models-action-stopping", row_extras)
        self.assertIn("models-action-retry", row_extras)
        self.assertIn("models-message-retry", row_extras)


if __name__ == "__main__":
    unittest.main()
