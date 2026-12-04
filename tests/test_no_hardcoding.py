"""The core must not name a company, a case, a tool of a particular deployment or a region (PLAN success criteria)."""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
BANNED = [r"Tai" r"pei", r"todo\.md", r"\bforge\b", r"output_ws", r"SKILL_forge", r"TC" r"AG", r"EX" r"OS", r"seungdaegoh", r"\bops/", r"from ops", r"import ops\b",
          r"Skill Forge", r"leader"]


class NoHardcodingTest(unittest.TestCase):
    def test_top_level_text_files_are_clean(self):
        """README, example settings and project files are public too."""
        hits = []
        for path in list(SRC.parent.glob("*.md")) + list(SRC.parent.glob("*.json")) + list(SRC.parent.glob("*.toml")):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for pat in BANNED[:-1] + [r"\bgoh\b", r"peter"]:
                    if re.search(pat, line):
                        hits.append("%s:%d %s" % (path.name, n, pat))
        self.assertEqual(hits, [])

    def test_source_is_clean(self):
        hits = []
        for path in SRC.rglob("*.py"):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                for pat in BANNED:
                    if pat == "leader" and "extensions" in path.parts:
                        continue            # plug-in vocabulary may use the word; the core may not
                    if re.search(pat, line, re.I if pat == "leader" else 0):
                        hits.append("%s:%d %s" % (path.relative_to(SRC), n, pat))
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
