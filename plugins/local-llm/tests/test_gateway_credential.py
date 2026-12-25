"""The gateway token stays in its file: private, replaceable, and in no log, record or other answer."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.adapters.gateway_credential import CredentialUnavailableError, GatewayCredential  # noqa: E402
from backend.adapters.platform_control import PlatformControl, PlatformUnavailableError  # noqa: E402
from backend.adapters.write_gate import NotActiveError, WriteGate  # noqa: E402
from harness import FakeServer, Machine, PREFIX, request  # noqa: E402

FAKE = "test-only-gateway-token-0123456789abcdef"


class TokenFile(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.gate = WriteGate()
        self.gate.open()
        self.credential = GatewayCredential(self.root, self.gate)

    def write(self, text: str, mode: int = 0o600) -> None:
        self.credential.path.unlink(missing_ok=True)
        self.credential.path.write_text(text)
        self.credential.path.chmod(mode)

    def test_a_sound_token_is_kept_and_an_exposed_one_is_replaced(self):
        self.write(FAKE + "\n")
        self.credential.ensure()
        self.assertEqual(self.credential.read(), FAKE)
        for mode in (0o644, 0o640, 0o666, 0o700):
            self.write(FAKE, mode)
            with self.assertRaises(CredentialUnavailableError):
                self.credential.matches(FAKE)
            self.credential.ensure()
            self.assertNotEqual(self.credential.read(), FAKE)
            self.assertEqual(self.credential.path.stat().st_mode & 0o777, 0o600)
        for text in ("", "short", "x" * 600, FAKE + " " + FAKE, "é" * 40):
            self.write(text)
            with self.assertRaises(CredentialUnavailableError, msg=text[:8]):
                self.credential.read()

    def test_the_token_of_an_earlier_release_is_carried_over_once(self):
        folder = self.root / "data"
        folder.mkdir()
        earlier = self.root / "router-inference.token"
        credential = GatewayCredential(folder, self.gate, earlier=earlier)
        earlier.write_text(FAKE)
        earlier.chmod(0o644)
        credential.ensure()
        self.assertNotEqual(credential.read(), FAKE)
        credential.path.unlink()
        earlier.chmod(0o600)
        credential.ensure()
        self.assertEqual((credential.read(), earlier.read_text()), (FAKE, FAKE))
        self.assertEqual(credential.path.stat().st_mode & 0o777, 0o600)
        credential.rotate()
        fresh = credential.read()
        credential.ensure()
        self.assertEqual(credential.read(), fresh)
        credential.path.chmod(0o644)
        credential.ensure()
        self.assertNotIn(credential.read(), (FAKE, fresh))
        self.assertEqual(earlier.read_text(), FAKE)

    def test_a_linked_file_is_neither_read_nor_written_through(self):
        outside = self.root / "outside"
        outside.write_text(FAKE)
        outside.chmod(0o600)
        self.credential.path.symlink_to(outside)
        with self.assertRaises(CredentialUnavailableError):
            self.credential.read()
        self.credential.ensure()
        self.assertFalse(self.credential.path.is_symlink())
        self.assertEqual(outside.read_text(), FAKE)

    def test_only_the_exact_token_matches_and_only_while_it_is_current(self):
        self.write(FAKE)
        for wrong in ("", FAKE[:-1], FAKE + "x", FAKE.upper(), "\udce9" * 4, "é"):
            self.assertFalse(self.credential.matches(wrong))
        self.assertTrue(self.credential.matches(FAKE))
        ours = self.credential.fingerprints()
        self.assertTrue(self.credential.is_ours({**ours, "ok": True}))
        self.credential.rotate()
        self.assertFalse(self.credential.matches(FAKE))
        self.assertFalse(self.credential.is_ours(ours))
        self.assertEqual([path.name for path in self.root.iterdir()], [self.credential.path.name])

    def test_both_fingerprints_are_needed(self):
        self.write(FAKE)
        ours = self.credential.fingerprints()
        for health in (None, {}, {"instance": ours["instance"]}, {**ours, "instance": "x"}, {**ours, "data_root_fingerprint": ""}):
            self.assertFalse(self.credential.is_ours(health), health)
        other = self.root / "other"
        other.mkdir()
        copied = GatewayCredential(other, self.gate)
        copied.path.write_text(FAKE)
        copied.path.chmod(0o600)
        self.assertEqual(copied.fingerprints()["instance"], ours["instance"])
        self.assertFalse(self.credential.is_ours(copied.fingerprints()))
        self.assertNotIn(FAKE, str(ours))

    def test_a_process_that_is_not_active_changes_nothing(self):
        self.write(FAKE)
        self.gate.close(timeout_s=0)
        with self.assertRaises(NotActiveError):
            self.credential.rotate()
        with self.assertRaises(CredentialUnavailableError):
            GatewayCredential(self.root).rotate()
        self.assertEqual(self.credential.read(), FAKE)


class ControlCredential(unittest.TestCase):
    def test_it_does_not_follow_a_redirect(self):
        elsewhere = FakeServer({"/": {"ok": True}, "/admit": {"ok": True}})
        self.addCleanup(elsewhere.close)

        def redirect(handler, _body):
            handler.send_response(302)
            handler.send_header("Location", f"{elsewhere.url}/admit")
            handler.end_headers()

        host = FakeServer({"/control/admit": redirect})
        self.addCleanup(host.close)
        with self.assertRaises(PlatformUnavailableError):
            PlatformControl(f"{host.url}/control/", "fake-control").call("admit", {})
        self.assertEqual(elsewhere.seen, [])


class TokenInterfaces(unittest.TestCase):
    def setUp(self):
        self.machine = Machine()
        self.addCleanup(self.machine.close)
        self.file = self.machine.plugin / "data/router-inference.token"

    def test_the_token_is_only_in_the_answer_that_reveals_it(self):
        self.file.write_text(FAKE)
        self.file.chmod(0o600)
        plugin = self.machine.start()
        status, shown = plugin.get("/gateway/token")
        self.assertEqual((status, shown["masked"]), (200, "••••••••" + FAKE[-4:]))
        self.assertEqual(set(shown), {"masked", "updated_at", "path_display"})
        revealed = plugin.post("/gateway/token/reveal", key=None)[1]
        self.assertEqual((revealed["token"], revealed["updated_at"]), (FAKE, shown["updated_at"]))
        self.assertEqual(request(plugin.port, "GET", f"{PREFIX}/gateway/token/reveal")[0], 404)

        status, rotated = plugin.post("/gateway/token/rotate", key="once")
        self.assertEqual((status, set(rotated)), (200, {"updated_at"}))
        fresh = self.file.read_text()
        self.assertNotEqual(fresh, FAKE)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(plugin.post("/gateway/token/rotate", key="once")[1], {**rotated, "replayed": True})
        self.assertEqual(self.file.read_text(), fresh)
        self.assertEqual(plugin.post("/gateway/token/rotate", key=None)[0], 400)

        answers = [plugin.get(path)[1] for path in ("/gateway/token", "/operations", "/models", "/logs", "/services")]
        answers += [plugin.internal(path)[1] for path in ("health", "local-models/endpoints", "local-models/configs")]
        plugin.stop()
        for token in (FAKE, fresh):
            self.assertNotIn(token, str(answers))
            for path in self.machine.root.rglob("*"):
                if path.is_file() and path != self.file:
                    self.assertNotIn(token.encode(), path.read_bytes(), path.name)

    def test_an_upgrade_keeps_the_token_agents_already_use(self):
        earlier = self.machine.plugin / "router-inference.token"
        earlier.write_text(FAKE)
        earlier.chmod(0o600)
        plugin = self.machine.start(active=False)
        self.assertFalse(self.file.exists())
        self.assertEqual(plugin.activate("take_over", 1)[0], 200)
        self.assertEqual((self.file.read_text(), earlier.read_text()), (FAKE, FAKE))

    def test_an_exposed_token_is_replaced_on_takeover_but_not_on_standby(self):
        self.file.write_text(FAKE)
        self.file.chmod(0o644)
        plugin = self.machine.start(active=False)
        status, body = plugin.get("/gateway/token")
        self.assertEqual((status, body["error"]["details"]["reason"]), (503, "provider.gateway.credentials_unavailable"))
        self.assertEqual(plugin.post("/gateway/token/rotate")[0], 503)
        self.assertEqual(self.file.read_text(), FAKE)
        self.assertEqual(plugin.activate("take_over", 1)[0], 200)
        self.assertNotEqual(self.file.read_text(), FAKE)
        self.assertEqual(os.stat(self.file).st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
