# -*- coding: utf-8 -*-
"""Every link in our own llms.txt must point to a file that is in this repository."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASES = ("https://marcellozamproni.com/agent-docs-fetch/",
         "https://raw.githubusercontent.com/Marcello00921/agent-docs-fetch/main/")


def broken(text):
    links = re.findall(r"^- \[[^\]]+\]\(([^)]+)\)", text, re.M)
    if not links:
        return ["no links"]
    bad = []
    for url in links:
        base = next((b for b in BASES if url.startswith(b)), None)
        if base is None or not (ROOT / url[len(base):]).is_file():
            bad.append(url)
    return bad


class LlmsTxt(unittest.TestCase):
    def test_links_exist(self):
        self.assertEqual(broken((ROOT / "llms.txt").read_text(encoding="utf-8")), [])

    def test_a_missing_file_is_caught(self):
        gone = BASES[0] + "GONE.md"
        self.assertEqual(broken("- [Gone](%s): x" % gone), [gone])


if __name__ == "__main__":
    unittest.main()
