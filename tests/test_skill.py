# -*- coding: utf-8 -*-
"""The skill folder must stay valid and carry the same script as the repository."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "fetch-docs"


def text(path):
    return path.read_bytes().replace(b"\r\n", b"\n").decode("utf-8")


def problems(skill_md, folder):
    """Rules from https://agentskills.io/specification that break an install or a listing."""
    found = []
    m = re.match(r"---\n(.*?)\n---\n(.+)", skill_md, re.S)
    if not m:
        return ["no front matter"]
    fields = dict(re.findall(r"^([a-z-]+): *(.*)$", m.group(1), re.M))
    name, desc = fields.get("name", ""), fields.get("description", "")
    if name != folder or len(name) > 64 or not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name):
        found.append("name")
    if not 1 <= len(desc) <= 1024 or ": " in desc or " #" in desc:
        found.append("description")
    if len(fields.get("compatibility", "")) > 500:
        found.append("compatibility")
    if m.group(2).count("\n") > 500:
        found.append("body too long")
    return found


class Skill(unittest.TestCase):
    def test_script_is_the_same(self):
        self.assertEqual(text(SKILL / "scripts" / "docs_fetch.py"), text(ROOT / "docs_fetch.py"),
                         "copy docs_fetch.py to skills/fetch-docs/scripts/")

    def test_front_matter(self):
        self.assertEqual(problems(text(SKILL / "SKILL.md"), SKILL.name), [])

    def test_flags_in_the_skill_exist(self):
        script = text(ROOT / "docs_fetch.py")
        for flag in set(re.findall(r"--[a-z][a-z-]+", text(SKILL / "SKILL.md"))):
            self.assertIn('"%s"' % flag, script)

    def test_negative_control_front_matter(self):
        good = text(SKILL / "SKILL.md")
        self.assertEqual(problems(good, "other-folder"), ["name"])
        self.assertEqual(problems(good.replace("description: ", "description: x: ", 1), SKILL.name),
                         ["description"])
        self.assertEqual(problems(good.replace("---\n", "", 1), SKILL.name), ["no front matter"])


if __name__ == "__main__":
    unittest.main()
