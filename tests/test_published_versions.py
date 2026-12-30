import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

from build_package import compute_package_digest  # noqa: E402
from generate_registry import _check_replaces, build_registry, withhold_unpublished_replaces  # noqa: E402
import published_versions as pv  # noqa: E402
from published_versions import check_index, published_versions  # noqa: E402
from sign_release import sign_file_offline, sign_market  # noqa: E402

DIGESTS = {"archive_sha256": "a" * 64, "package_digest": "sha256:" + "a" * 64}
DIGEST_NAMES = tuple(DIGESTS)
OTHER = {"archive_sha256": "b" * 64, "package_digest": "sha256:" + "b" * 64}


def _index(version: str, digests: dict[str, str], **extra: str) -> list[dict[str, object]]:
    return [{"plugin_id": "sample", "versions": [{"version": version, **digests, **extra}]}]


class PublishedVersionGateTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self._git("init", "--quiet")
        self._git("commit", "--quiet", "--allow-empty", "-m", "start")

    def _git(self, *args: str) -> None:
        identity = ("-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false")
        subprocess.run(["git", "-C", str(self.root), *identity, *args], check=True, capture_output=True)

    def _commit(self, plugins: list[dict[str, object]], *, signed: bool) -> None:
        (self.root / "registry.json").write_text(json.dumps({"plugins": plugins}), encoding="utf-8")
        if signed:
            with (self.root / "registry.json.sig").open("a", encoding="utf-8") as sig:
                sig.write("placeholder\n")
        self._git("add", "-A", ".")
        self._git("commit", "--quiet", "--allow-empty", "-m", "state")

    def test_changed_content_under_a_published_version_is_refused(self) -> None:
        self._commit(_index("0.1.0", DIGESTS), signed=True)
        with self.assertRaisesRegex(ValueError, "raise the plugin version"):
            check_index(self.root, _index("0.1.0", OTHER))

    def test_an_overwrite_that_was_committed_and_signed_is_still_refused(self) -> None:
        self._commit(_index("0.1.0", DIGESTS), signed=True)
        self._commit(_index("0.1.0", OTHER), signed=True)
        with self.assertRaisesRegex(ValueError, "already published"):
            check_index(self.root, _index("0.1.0", OTHER))

    def test_raised_version_passes(self) -> None:
        self._commit(_index("0.1.0", DIGESTS), signed=True)
        check_index(self.root, _index("0.1.1", OTHER))

    def test_first_publication_and_unsigned_drafts_pass(self) -> None:
        check_index(self.root, _index("0.1.0", DIGESTS))
        self._commit(_index("0.1.0", DIGESTS), signed=False)
        check_index(self.root, _index("0.1.0", OTHER))

    def test_re_signing_the_same_content_passes(self) -> None:
        self._commit(_index("0.1.0", DIGESTS, key_id="old", released_at="then"), signed=True)
        check_index(self.root, _index("0.1.0", DIGESTS, key_id="new", released_at="now"))

    def test_missing_history_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as plain, self.assertRaisesRegex(ValueError, "unavailable"):
            published_versions(Path(plain))

    def test_id_and_version_spelling_cannot_dodge_the_gate(self) -> None:
        self._commit(_index("0.1.0", DIGESTS), signed=True)
        for plugin_id, version in (("Sample", "0.1.0"), ("sample ", " 0.1.0"), ("SAMPLE", "0.1.0 ")):
            with self.subTest(plugin_id=plugin_id, version=version):
                plugins = [{"plugin_id": plugin_id, "versions": [{"version": version, **OTHER}]}]
                with self.assertRaisesRegex(ValueError, "already published"):
                    check_index(self.root, plugins)

    def test_digest_case_and_padding_do_not_matter(self) -> None:
        self._commit(_index("0.1.0", DIGESTS), signed=True)
        shouted = {name: f" {value.upper()} " for name, value in DIGESTS.items()}
        check_index(self.root, _index("0.1.0", shouted))

    def test_a_published_version_must_carry_comparable_digests(self) -> None:
        self._commit(_index("0.1.0", DIGESTS), signed=True)
        for missing in DIGEST_NAMES:
            with self.subTest(missing=missing):
                partial = {k: v for k, v in DIGESTS.items() if k != missing}
                with self.assertRaisesRegex(ValueError, "no .* to compare"):
                    check_index(self.root, _index("0.1.0", partial))
        with self.assertRaisesRegex(ValueError, "no .* to compare"):
            check_index(self.root, _index("0.1.0", {}))

    def test_remote_main_history_counts_even_when_head_lacks_it(self) -> None:
        self._commit(_index("0.1.0", DIGESTS), signed=True)
        published = subprocess.run(
            ["git", "-C", str(self.root), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        self._git("update-ref", "refs/remotes/origin/main", published)
        self._git("checkout", "--quiet", "--orphan", "stray")
        self._git("rm", "-rq", "--cached", ".")
        self._git("commit", "--quiet", "--allow-empty", "-m", "unrelated")
        with self.assertRaisesRegex(ValueError, "already published"):
            check_index(self.root, _index("0.1.0", OTHER))

    def test_a_signature_without_signing_commits_is_an_error(self) -> None:
        self._commit(_index("0.1.0", DIGESTS), signed=True)
        real = pv._git

        def blind(root: Path, *args: str) -> str:
            return "" if args[0] == "log" else real(root, *args)

        with mock.patch.object(pv, "_git", blind), self.assertRaisesRegex(ValueError, "no signing commit"):
            published_versions(self.root)

    def test_signing_a_plugin_archive_checks_its_content(self) -> None:
        manifest = json.dumps({"plugin_id": "sample", "version": "0.1.0"}).encode()
        listed = {"soiadeck-plugin.json": __import__("hashlib").sha256(manifest).hexdigest()}
        digests = {"package_digest": compute_package_digest(listed), "archive_sha256": "c" * 64}
        self._commit(_index("0.1.0", digests), signed=True)
        with tempfile.TemporaryDirectory() as outside:
            key = Path(outside) / "key"
            key.write_text("placeholder", encoding="utf-8")

            def archive(extra: bytes) -> Path:
                path = Path(outside) / "sample-0.1.0.zip"
                with zipfile.ZipFile(path, "w") as zf:
                    zf.writestr("soiadeck-plugin.json", manifest)
                    if extra:
                        zf.writestr("backend/main.py", extra)
                    zf.writestr("checksums.txt", "ignored\n")
                return path

            with self.assertRaisesRegex(ValueError, "already published"):
                sign_file_offline(archive(b"changed"), key, Path(outside) / "out.sig", repo_root=self.root, key_id="k")
            # Same content passes the gate and only then fails on the placeholder key.
            with self.assertRaises(Exception) as caught:
                sign_file_offline(archive(b""), key, Path(outside) / "out.sig", repo_root=self.root, key_id="k")
            self.assertNotIn("already published", str(caught.exception))

    def test_signing_any_registry_document_checks_the_index_whatever_its_name(self) -> None:
        self._commit(_index("0.1.0", DIGESTS), signed=True)
        with tempfile.TemporaryDirectory() as outside:
            key = Path(outside) / "key"
            key.write_text("placeholder", encoding="utf-8")
            doc = Path(outside) / "renamed.json"
            doc.write_text(
                json.dumps({"schema": "soiadeck.plugin-registry/v1", "plugins": _index("0.1.0", OTHER)}),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "already published"):
                sign_file_offline(doc, key, Path(outside) / "out.sig", repo_root=self.root, key_id="k")

    def test_market_signing_refuses_before_reading_the_key(self) -> None:
        key_id = "test-key"
        release = dict(DIGESTS, version="0.1.0", key_id=key_id)
        release["signature_url"] = f"https://example.invalid/sample-0.1.0.zip.{key_id}.sig"
        self._commit([{"plugin_id": "sample", "versions": [dict(release, **OTHER)]}], signed=True)
        (self.root / "registry.json").write_text(
            json.dumps({"plugins": [{"plugin_id": "sample", "versions": [release]}]}), encoding="utf-8"
        )
        with tempfile.TemporaryDirectory() as outside:
            key_file = Path(outside) / "not-a-key"
            key_file.write_text("placeholder", encoding="utf-8")
            output = Path(outside) / "signatures"
            with self.assertRaisesRegex(ValueError, "already published"):
                sign_market(self.root, Path(outside), key_file, output)
            self.assertFalse(output.exists())


class ReplacesDeclarationTests(unittest.TestCase):
    def test_every_renamed_plugin_declares_its_former_id(self) -> None:
        declared = {
            entry["plugin_id"]: entry["replaces"] for entry in build_registry(REPO_ROOT)["plugins"] if "replaces" in entry
        }
        self.assertEqual(len(declared), 13)
        self.assertEqual(declared["soiadeck-acp-si-agent"], ["agent-si"])

    def test_malformed_replaces_is_refused(self) -> None:
        for bad in ([], "agent-si", [""], ["Agent-Si"], [3], ["a-b", "a-b"], ["taken"]):
            with self.subTest(replaces=bad), self.assertRaises(ValueError):
                _check_replaces([{"plugin_id": "taken"}, {"plugin_id": "new", "replaces": bad}])
        _check_replaces([{"plugin_id": "new", "replaces": ["old-one", "old-two"]}])

    def test_declarations_stay_out_of_an_index_signed_without_them(self) -> None:
        rendered = [{"plugin_id": "new", "replaces": ["old"]}]
        self.assertEqual(withhold_unpublished_replaces(rendered, [{"plugin_id": "new"}]), [{"plugin_id": "new"}])
        self.assertEqual(withhold_unpublished_replaces(rendered, rendered), rendered)


if __name__ == "__main__":
    unittest.main()
