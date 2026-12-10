"""The entry skill's intent table, the internal skill headers, and `skill internal`."""
import unittest
import tempfile
import json
import re
import subprocess
import sys
from pathlib import Path


from release_ops.supervisor.skills import core_skill_root, internal_skill_names, read_internal_skill
from release_ops.supervisor.workflow import _RETRY_TARGETS, _ROUTES

SRC = Path(__file__).resolve().parents[1] / "src"
HEADER = ("## Input", "## Records to read", "## Records to write", "## Commands", "## Ask the user when", "## Extension rules first")


def cli(tmp_path, *args):
    (tmp_path / "ws").mkdir(exist_ok=True)
    return subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(tmp_path / "ws"), *args],
                          env={"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin", "RELEASE_OPS_STATE_DIR": str(tmp_path / "state")},
                          capture_output=True, text=True)


def intent_table():
    """{intent: (internal skill names in order)} read from the table in the talk SKILL.md."""
    text = (core_skill_root() / "talk" / "SKILL.md").read_text(encoding="utf-8")
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) >= 2 and cells[0].startswith("`"):
            rows[cells[0].strip("`")] = tuple(re.findall(r"`([a-z-]+)`", cells[1]))
    return rows


class InternalSkillsTest(unittest.TestCase):
    def fresh(self):
        """A new temporary folder (and, for stack tests, a workspace that has run setup)."""
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        tmp_path = Path(holder.name)
        return tmp_path

    def test_the_intent_table_in_the_entry_skill_is_the_routing_in_code(self):
        table = intent_table()
        for intent, skills in _ROUTES.items():
            assert table.get(intent) == skills, "intent %s: SKILL.md has %s, code has %s" % (intent, table.get(intent), skills)
        assert "retry" in table
        assert set(table) == set(_ROUTES) | {"retry"}

    def test_the_retry_row_names_every_retry_target(self):
        text = (core_skill_root() / "talk" / "SKILL.md").read_text(encoding="utf-8")
        for target in _RETRY_TARGETS:
            assert "`%s`" % target in text

    def test_every_internal_skill_has_the_common_header(self):
        for name in internal_skill_names():
            with self.subTest(name=name):
                text = read_internal_skill(name)
                positions = [text.find(section) for section in HEADER]
                assert all(pos >= 0 for pos in positions), "%s lacks %s" % (name, [h for h, p in zip(HEADER, positions) if p < 0])
                assert positions == sorted(positions), "%s: header sections are out of order" % name

    def test_skill_internal_lists_and_reads_without_a_tool_pointer(self):
        tmp_path = self.fresh()
        listed = json.loads(cli(tmp_path, "skill", "internal").stdout)["internal_skills"]
        assert [item["name"] for item in listed] == internal_skill_names()
        assert all(item["summary"] for item in listed)
        shown = cli(tmp_path, "skill", "internal", "retry-workflow")
        assert shown.returncode == 0 and "retry" in shown.stdout.lower()
        assert shown.stdout == read_internal_skill("retry-workflow")
        assert cli(tmp_path, "skill", "internal", "nope").returncode == 1
        assert cli(tmp_path, "skill", "internal", "../talk").returncode == 1
        names = [item["name"] for item in json.loads(cli(tmp_path, "skill", "list").stdout)["skills"]]
        assert "run" not in names and "retry-workflow" not in names


class SkillTextTest(unittest.TestCase):
    """Rules a real agent missed in the first trial (2026-12-10), and the tracked copy of the packaged skills."""

    def text(self, relative):
        return " ".join((core_skill_root() / relative / "SKILL.md").read_text(encoding="utf-8").split())

    def test_the_tracked_state_folder_copy_equals_the_packaged_skills(self):
        copy = SRC.parent / "skills"
        for source in sorted(core_skill_root().rglob("SKILL.md")):
            relative = source.relative_to(core_skill_root())
            if (copy / relative).is_file():
                with self.subTest(skill=str(relative)):
                    assert (copy / relative).read_bytes() == source.read_bytes(), "setup would overwrite the edited copy"

    def test_the_talk_step_is_closed_before_an_autonomous_step(self):
        for relative in ("talk", "internal/run"):
            assert "before you start an autonomous step" in self.text(relative), relative

    def test_the_entry_skill_itself_states_the_rules_a_smaller_model_skipped(self):
        entry = self.text("talk")
        assert "read every internal skill in its row" in entry
        assert "A title is not a completion criterion" in entry

    def test_the_first_plan_holds_every_item_of_the_source_list(self):
        assert "save every item it holds" in self.text("internal/plan")

    def test_a_title_is_not_a_completion_criterion_and_the_users_words_are_kept(self):
        for relative in ("internal/request-intake", "internal/plan"):
            assert "A title is not a completion criterion" in self.text(relative), relative
            assert "in the user's own words" in self.text(relative), relative


if __name__ == "__main__":
    unittest.main()
