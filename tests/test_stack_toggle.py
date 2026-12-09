"""`stack disable|enable`, and the declaration Core writes for a folder that has none (DESIGN §10.5-§10.6)."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from tests.helpers import TempRoot

SRC = Path(__file__).resolve().parents[1] / "src"
MODULE = '''
from release_ops.ext.api import Cycle, Step

def register(registry):
    registry.add_cycle(Cycle("toggle-cycle", (Step("mull", "attended"),)))
'''


def tree(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts}


class StackCase(TempRoot):
    def setUp(self):
        super().setUp()
        self.ws = self.root / "ws"
        self.ws.mkdir()
        self.ok("setup")
        self.lib = self.ws / "libs" / "notes"
        self.write("skills/review/SKILL.md", "---\nname: review\ndescription: review notes\n---\nbody\n")
        self.write("docs/guide.md", "# guide\n")
        self.write("AGENTS.md", "rules\n")

    def write(self, relative, text):
        path = self.lib / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def cli(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("RELEASE_OPS")}
        env.update(PYTHONPATH=str(SRC), RELEASE_OPS_STATE_DIR=str(self.root / "state"), PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.ws), *args],
                              env=env, capture_output=True, text=True)

    def ok(self, *args):
        done = self.cli(*args)
        self.assertEqual(done.returncode, 0, "%s: %s%s" % (args, done.stdout, done.stderr))
        return done

    def out(self, *args):
        return json.loads(self.ok(*args).stdout)

    def skills(self):
        return sorted(item["name"] for item in self.out("skill", "list")["skills"])

    def row(self, name="notes"):
        return next(item for item in self.out("stack", "list")["stacks"] if item["name"] == name)

    def declaration(self, name="notes"):
        return self.root / "state" / "stacks" / name / "stack.json"


class GeneratedDeclarationTest(StackCase):
    def test_attaching_a_folder_without_a_declaration_writes_one_outside_the_folder(self):
        before = tree(self.lib)
        self.assertFalse(self.declaration().exists())
        self.out("stack", "inspect", "libs/notes")
        self.assertFalse(self.declaration().exists())                     # inspect only reads
        self.ok("stack", "attach", "libs/notes")
        data = json.loads(self.declaration().read_text(encoding="utf-8"))
        self.assertEqual((data["name"], data["api_version"]), ("notes", 1))
        self.assertEqual(data["sources"], [{"path": "libs/notes", "skills": ["skills/review"], "knowledge": ["docs"], "policy": ["AGENTS.md"]}])
        self.assertNotIn("module", data)                                   # never chosen automatically
        self.assertEqual(tree(self.lib), before)                           # the source folder is not written to

    def test_sync_rescans_an_untouched_declaration(self):
        self.ok("stack", "attach", "libs/notes")
        self.write("skills/second/SKILL.md", "---\nname: second\ndescription: x\n---\n")
        self.ok("stack", "sync")
        self.assertEqual(self.skills(), ["review", "second"])
        self.assertIn("skills/second", self.declaration().read_text(encoding="utf-8"))

    def test_an_edited_declaration_is_followed_from_then_on(self):
        self.ok("stack", "attach", "libs/notes")
        self.write("skills/second/SKILL.md", "---\nname: second\ndescription: x\n---\n")
        data = json.loads(self.declaration().read_text(encoding="utf-8"))
        data["sources"] = [{"path": "libs/notes", "skills": ["skills/review"]}]
        self.declaration().write_text(json.dumps(data), encoding="utf-8")
        for _ in range(2):                                                 # the edit is not overwritten by a later sync
            self.ok("stack", "sync")
            self.assertEqual(self.skills(), ["review"])
            self.assertEqual(json.loads(self.declaration().read_text(encoding="utf-8")), data)

    def test_a_module_added_by_hand_runs_only_after_approval(self):
        self.ok("stack", "attach", "libs/notes")
        self.write("src/toggle_mod/__init__.py", MODULE)
        data = json.loads(self.declaration().read_text(encoding="utf-8"))
        data["module"] = {"name": "toggle_mod", "path": "libs/notes/src"}
        data["code"] = ["libs/notes/src"]
        self.declaration().write_text(json.dumps(data), encoding="utf-8")
        self.ok("stack", "sync")
        self.assertNotIn("toggle-cycle", self.ok("checkup").stdout)
        digest = self.row()["code_sha256"]
        self.ok("stack", "approve", "notes", "--sha", digest)
        self.assertIn("toggle-cycle", self.ok("checkup").stdout)

    def test_an_edit_that_leaves_the_folder_is_refused_and_runs_nothing(self):
        self.ok("stack", "attach", "libs/notes")
        data = json.loads(self.declaration().read_text(encoding="utf-8"))
        data["sources"] = [{"path": "libs", "skills": ["."]}]
        self.declaration().write_text(json.dumps(data), encoding="utf-8")
        warnings = self.out("stack", "sync")["warnings"]
        self.assertTrue(any("outside the stack folder" in line for line in warnings), warnings)

    def test_detach_removes_an_untouched_declaration_and_keeps_an_edited_one_aside(self):
        self.ok("stack", "attach", "libs/notes")
        self.ok("stack", "detach", "notes")
        self.assertFalse(self.declaration().exists())
        self.ok("stack", "attach", "libs/notes")
        self.declaration().write_text(self.declaration().read_text(encoding="utf-8") + "\n", encoding="utf-8")
        got = self.out("stack", "detach", "notes")
        self.assertFalse(self.declaration().exists())
        self.assertTrue(Path(got["kept_declaration"]).is_file())


class PointerFolderTest(StackCase):
    def test_a_tool_pointer_beside_the_master_is_not_a_second_skill(self):
        self.write(".claude/skills/review/SKILL.md", "---\nname: review\ndescription: pointer\n---\n")
        self.write(".agents/skills/review/SKILL.md", "---\nname: review\ndescription: pointer\n---\n")
        self.ok("stack", "attach", "libs/notes")
        self.assertEqual(self.skills(), ["review"])
        self.ok("skill", "show", "review")

    def test_a_folder_that_keeps_its_skills_only_there_still_offers_them(self):
        os.unlink(self.lib / "skills" / "review" / "SKILL.md")
        self.write(".claude/skills/review/SKILL.md", "---\nname: review\ndescription: only copy\n---\n")
        self.ok("stack", "attach", "libs/notes")
        self.assertEqual(self.skills(), ["review"])


class ToggleTest(StackCase):
    def test_disable_hides_the_stack_and_enable_brings_it_back(self):
        self.ok("stack", "attach", "libs/notes")
        settings = (self.ws / "ops.json").read_bytes()
        before = tree(self.lib)
        self.ok("stack", "disable", "notes")
        self.assertEqual(self.skills(), [])
        self.assertIs(self.row()["enabled"], False)
        self.ok("stack", "sync")                                           # sync does not turn it on
        self.assertEqual(self.skills(), [])
        self.ok("stack", "enable", "notes")
        self.assertEqual(self.skills(), ["review"])
        self.assertIs(self.row()["enabled"], True)
        self.assertEqual(((self.ws / "ops.json").read_bytes(), tree(self.lib)), (settings, before))

    def test_a_disabled_stack_runs_no_code_and_enable_needs_no_new_approval_unless_the_code_changed(self):
        self.write("stack.json", json.dumps({"name": "notes", "api_version": 1, "sources": [{"path": ".", "skills": ["skills"]}],
                                             "module": {"name": "toggle_mod", "path": "src"}, "code": ["src"]}))
        self.write("src/toggle_mod/__init__.py", MODULE)
        digest = self.out("stack", "inspect", "libs/notes")["code_sha256"]
        self.ok("stack", "attach", "libs/notes", "--approve-code", digest)
        self.ok("stack", "disable", "notes")
        self.assertNotIn("toggle-cycle", self.ok("checkup").stdout)
        self.ok("stack", "enable", "notes")
        self.assertIn("toggle-cycle", self.ok("checkup").stdout)
        self.ok("stack", "disable", "notes")
        self.write("src/toggle_mod/__init__.py", MODULE + "# changed\n")
        self.ok("stack", "enable", "notes")
        self.assertNotIn("toggle-cycle", self.ok("checkup").stdout)
        self.assertIn("code changed", self.row()["code"])

    def test_disabling_the_plan_owner_does_not_hand_the_plan_back(self):
        self.write("stack.json", json.dumps({"name": "notes", "api_version": 1, "sources": [{"path": ".", "skills": ["skills"]}],
                                             "plan_source": "todo.md"}))
        self.ok("stack", "attach", "libs/notes", "--approve-plan")
        got = self.out("stack", "disable", "notes")
        self.assertIs(got["plan_owner"], True)
        self.assertEqual(self.out("plan", "show")["owner"], "notes")

    def test_unknown_names_are_one_line_errors(self):
        for command in ("disable", "enable"):
            done = self.cli("stack", command, "nope")
            self.assertNotEqual(done.returncode, 0)
            self.assertNotIn("Traceback", done.stderr)


class AttachAgainTest(StackCase):
    def test_the_same_folder_again_changes_nothing(self):
        self.ok("stack", "attach", "libs/notes")
        listed = (self.root / "state" / "attached.json").read_bytes()
        got = self.out("stack", "attach", "libs/notes")
        self.assertIs(got["already_attached"], True)
        self.assertEqual((self.root / "state" / "attached.json").read_bytes(), listed)

    def test_an_approval_given_the_second_time_is_applied(self):
        self.write("stack.json", json.dumps({"name": "notes", "api_version": 1, "sources": [{"path": ".", "skills": ["skills"]}],
                                             "module": {"name": "toggle_mod", "path": "src"}, "code": ["src"], "plan_source": "todo.md"}))
        self.write("src/toggle_mod/__init__.py", MODULE)
        first = self.out("stack", "attach", "libs/notes")
        self.assertEqual(first["pending"], ["code approval", "plan file approval"])
        got = self.out("stack", "attach", "libs/notes", "--approve-code", first["code_sha256"], "--approve-plan")
        self.assertEqual(got["pending"], [])
        self.assertIn("toggle-cycle", self.ok("checkup").stdout)
        self.assertEqual(self.out("plan", "show")["owner"], "notes")

    def test_a_second_attach_never_approves_what_the_user_did_not_see(self):
        self.write("stack.json", json.dumps({"name": "notes", "api_version": 1, "sources": [{"path": ".", "skills": ["skills"]}],
                                             "plan_source": "todo.md"}))
        self.ok("stack", "attach", "libs/notes")
        self.write("stack.json", json.dumps({"name": "notes", "api_version": 1, "sources": [{"path": ".", "skills": ["skills"]}],
                                             "plan_source": "other.md"}))
        done = self.cli("stack", "attach", "libs/notes", "--approve-plan")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(self.out("plan", "show")["owner"], "core")

    def test_another_folder_under_the_same_name_is_refused(self):
        self.ok("stack", "attach", "libs/notes")
        (self.ws / "elsewhere" / "notes").mkdir(parents=True)
        done = self.cli("stack", "attach", "elsewhere/notes")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("already attached", done.stderr)

    def test_folders_without_a_declaration_do_not_share_a_skill_name(self):
        other = self.ws / "libs" / "other" / "skills" / "review"
        other.mkdir(parents=True)
        (other / "SKILL.md").write_text("---\nname: review\ndescription: other\n---\n", encoding="utf-8")
        self.ok("stack", "attach", "libs/notes")
        self.ok("stack", "attach", "libs/other")
        self.assertEqual(self.skills(), ["other-review", "review"])
        self.ok("skill", "show", "other-review")


if __name__ == "__main__":
    unittest.main()
