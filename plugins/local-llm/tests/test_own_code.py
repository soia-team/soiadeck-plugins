"""A model runs its own code only with a permission for exactly that model."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.domain.launch_command import model_arguments, runs_model_code  # noqa: E402
from harness import FakeServer, ModelCase  # noqa: E402


class OwnCode(ModelCase):
    def test_every_way_to_write_the_flag_needs_permission(self):
        plugin = self.ready("Alpha")
        row = self.rows(plugin)["Alpha"]
        base = f"mlx_lm.server --model {row['path']} --port {row['port']}"
        for flag in (
            "--trust-remote-code",
            '--trust-remote-"code"',
            "--trust-remote\\-code",
            "--trust-remote-code=true",
            "--trust_remote_code",
            "--trust-remote-code --trust-remote-code",
            "--log-level INFO --trust-remote-code",
            "--trust-remote",
            "--tr",
        ):
            with self.subTest(flag):
                self.edit_configuration("Alpha", cmd=f"{base} {flag}")
                answer = plugin.post("/models/start", {"config": "Alpha"})
                self.refused(answer, 409, "security.trust_remote_code_not_authorized")
        for shell in ("sh", "/bin/bash", "env sh", "nice -n 5 sh", "nohup /bin/zsh"):
            with self.subTest(shell):
                self.edit_configuration("Alpha", cmd=f"{shell} -c '{base} --trust-remote-\"code\"'")
                self.refused(plugin.post("/models/start", {"config": "Alpha"}), 409, "provider.model.command_unsupported")
        self.assertEqual(self.machine.model_processes(), [])

    def test_permission_for_one_model_does_not_cover_another(self):
        host = FakeServer({"/control/audit": {"audit_seq": 1}})
        self.addCleanup(host.close)
        for name in ("Alpha", "Beta"):
            (self.machine.add_model(name) / "code.py").write_text("pass\n")
        alpha, beta = self.machine.models / "Alpha", self.machine.models / "Beta"
        plugin = self.machine.start(PLUGIN_MODEL_GATEWAY_CONTROL_URL=f"{host.url}/control/")
        plugin.rescanned_models()
        allow = {"name": "Alpha", "enabled": True, "high_risk_confirmed": True}
        self.assertEqual(plugin.post("/models/trust-remote-code", allow)[0], 200)
        port = self.rows(plugin)["Alpha"]["port"]
        for models in (
            f"--model {beta}",
            f"--model={beta}",
            f"--model {alpha} --model {beta}",
            f"--model {alpha} --mod {beta}",
            f"--model {alpha} --mod={beta}",
            f"--model {alpha} --draft-model {beta}",
            "",
        ):
            with self.subTest(models):
                self.edit_configuration("Alpha", cmd=f"mlx_lm.server {models} --port {port} --trust-remote-code")
                answer = plugin.post("/models/start", {"config": "Alpha"})
                self.refused(answer, 409, "security.trust_remote_code_path_mismatch")
        self.assertEqual(self.machine.model_processes(), [])
        same = f"{self.machine.models}/../{self.machine.models.name}/Alpha"
        self.edit_configuration("Alpha", cmd=f"mlx_lm.server --model {same} --port {port} --trust-remote-code")
        done = plugin.finished(plugin.post("/models/start", {"config": "Alpha"}))
        self.assertEqual(done["state"], "succeeded", done)

    def test_the_real_argument_parser_agrees(self):
        """The same options, parsed the way the inference server does it."""
        parser = argparse.ArgumentParser(exit_on_error=False)
        parser.add_argument("--trust-remote-code", action="store_true")
        for name in ("--model", "--draft-model", "--temp", "--top-p", "--top-k", "--max-tokens", "--min-p"):
            parser.add_argument(name)
        flag = "--trust-remote-code"
        for length in range(3, len(flag) + 1):
            written = ["server", "--model", "a", flag[:length]]
            try:
                effective = parser.parse_args(written[1:]).trust_remote_code
            except (argparse.ArgumentError, SystemExit):
                effective = False
            if effective:
                self.assertTrue(runs_model_code(written), written)
        for length in range(3, len("--model") + 1):
            option = "--model"[:length]
            for written in (["server", "--model", "a", option, "b"], ["server", "--model", "a", f"{option}=b"]):
                try:
                    used = parser.parse_args(written[1:]).model
                except (argparse.ArgumentError, SystemExit):
                    continue
                self.assertIn(used, model_arguments(written))
        self.assertFalse(runs_model_code(["server", "--model", "a", "--temp", "1", "--top-p", "1", "--t", "1"]))
        self.assertEqual(model_arguments(["python3", "-m", "mlx_lm.server", "--model", "a"]), ["a"])


if __name__ == "__main__":
    unittest.main()
