"""Sentences travel as codes, and nothing in the backend is written in another language."""

from __future__ import annotations

from pathlib import Path
import re
import string
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.messages import MESSAGES, Message, fields, say  # noqa: E402

SOURCES = sorted((ROOT / "backend").rglob("*.py"))
CJK = re.compile("[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]")


class Messages(unittest.TestCase):
    def test_backend_text_is_english(self):
        for path in SOURCES:
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                self.assertIsNone(CJK.search(line), f"{path.name}:{number}")

    def test_every_code_used_exists_and_every_code_is_used(self):
        code = "|".join(re.escape(item) for item in MESSAGES)
        used = set()
        for path in SOURCES:
            if path.name == "messages.py":
                continue
            source = path.read_text(encoding="utf-8")
            for found in re.findall(r"(?:Message|(?<!\.)\btext)\(\s*\"([\w.]+)\"|say\(\s*\"\w+\",\s*\"([\w.]+)\"", source):
                self.assertTrue((found[0] or found[1]) in MESSAGES, f"{path.name}: {found}")
            used.update(re.findall(rf"\"({code})\"", source))
            for prefix in re.findall(r"f\"([a-z]+\.)\{", source):
                used.update(item for item in MESSAGES if item.startswith(prefix))
        self.assertEqual(set(MESSAGES) - used, set())

    def test_a_sentence_carries_its_code_and_arguments(self):
        block = say("note", "cache_age", minutes=3)
        self.assertEqual((block["note_code"], block["note_args"]), ("cache_age", {"minutes": 3}))
        self.assertIn("3", block["note"])
        self.assertEqual(fields("error", None), {"error": None, "error_code": None, "error_args": None})
        for code, template in MESSAGES.items():
            names = {name for _, name, _, _ in string.Formatter().parse(template) if name}
            self.assertTrue(str(Message(code, **dict.fromkeys(names, "x"))), code)


if __name__ == "__main__":
    unittest.main()
