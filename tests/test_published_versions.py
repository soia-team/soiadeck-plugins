import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

from generate_registry import build_registry, withhold_unpublished_replaces  # noqa: E402
from published_versions import check_index, published_versions  # noqa: E402
from sign_release import sign_market  # noqa: E402

DIGESTS = {"archive_sha256": "a" * 64, "package_digest": "sha256:" + "a" * 64}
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

    def test_declarations_stay_out_of_an_index_signed_without_them(self) -> None:
        rendered = [{"plugin_id": "new", "replaces": ["old"]}]
        self.assertEqual(withhold_unpublished_replaces(rendered, [{"plugin_id": "new"}]), [{"plugin_id": "new"}])
        self.assertEqual(withhold_unpublished_replaces(rendered, rendered), rendered)


if __name__ == "__main__":
    unittest.main()
