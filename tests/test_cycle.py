import subprocess
import sys
import unittest
from pathlib import Path

from release_ops.ext.api import Cycle, Step
from release_ops.ext.registry import Registry
from release_ops.ledger import user_time as ut
from tests.helpers import TZ, TempRoot


def talk_work():
    return Cycle("talk-work", [Step("talk", "attended"), Step("work", "autonomous", trigger="scheduled")], handoff="action_items")


class CycleTest(TempRoot):
    def test_step_and_cycle_validate(self):
        with self.assertRaises(ValueError):
            Step("x", "unattended")
        with self.assertRaises(ValueError):
            Step("x", "attended", trigger="sometimes")
        with self.assertRaises(ValueError):
            Cycle("c", [])
        with self.assertRaises(ValueError):
            Cycle("c", [Step("a", "attended"), Step("a", "autonomous")])

    def test_registry_refuses_a_step_with_two_kinds_and_duplicate_ids(self):
        reg = Registry()
        reg.add_cycle(talk_work())
        with self.assertRaises(ValueError):
            reg.add_cycle(Cycle("other", [Step("talk", "autonomous")]))       # talk is attended in Core's own cycle
        with self.assertRaises(ValueError):
            reg.add_cycle(talk_work())                                        # same id
        reg.add_cycle(Cycle("see-do", [Step("see", "attended"), Step("work", "autonomous")]))   # a shared step name with the same kind is fine
        self.assertEqual([c.id for c in reg.cycles], ["core", "talk-work", "see-do"])

    def test_user_time_takes_step_kinds_from_cycles_without_settings(self):
        reg = Registry()
        reg.add_cycle(talk_work())
        ctx = self.ctx("2026-11-30T09:00:00" + TZ)
        self.assertEqual(ut.run(ctx, reg, "start", "talk").code, 0)                 # attended: timed
        self.assertEqual(ut.run(ctx, reg, "call", "work").code, 0)                  # autonomous: only counted
        self.assertEqual(ut.run(ctx, reg, "call", "talk").code, 1)                  # attended steps are not "call" steps
        self.assertEqual(ut.run(ctx, reg, "start", "work").code, 1)                 # autonomous steps are not timed

    def test_autonomous_step_is_never_cut_off_by_the_person_limit(self):
        self.settings["user_time"] = {"daily_minutes": 5, "weekly_minutes": 5}
        reg = Registry()
        reg.add_cycle(talk_work())
        ctx = self.ctx("2026-11-30T09:00:00" + TZ)
        ut.run(ctx, reg, "add", "talk", minutes=50)
        self.assertEqual(ut.run(ctx, reg, "start", "talk").code, ut.EXIT_LIMIT)     # attended is stopped at the limit
        r = ut.run(ctx, reg, "call", "work")
        self.assertEqual(r.code, 0)                                                 # autonomous continues, with the warning text
        self.assertTrue(r.out)

    def test_cli_lists_cycles_from_a_plugin(self):
        pkg = self.root / "plug"
        pkg.mkdir()
        (pkg / "tw_ext.py").write_text(
            "from release_ops.ext.api import Cycle, Step\n"
            "def register(r):\n"
            "    r.add_cycle(Cycle('talk-work', [Step('talk', 'attended'), Step('work', 'autonomous', trigger='scheduled')], handoff='action_items'))\n",
            encoding="utf-8")
        self.settings["extensions"] = ["tw_ext"]
        self.write_settings()
        env = {"PYTHONPATH": "%s:%s" % (Path(__file__).resolve().parents[1] / "src", pkg), "PATH": "/usr/bin:/bin"}
        run = lambda *a: subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), *a], cwd=self.cwd, env=env, capture_output=True, text=True)
        self.assertEqual(run("cycle", "list").stdout.strip().splitlines(),
                         ["core\ttalk(attended) -> work(autonomous)\tbuilt-in", "talk-work\ttalk(attended) -> work(autonomous)"])
        shown = run("cycle", "show", "talk-work").stdout
        self.assertIn("handoff: action_items", shown)
        self.assertIn("scheduled", shown)
        self.assertEqual(run("cycle", "show", "nope").returncode, 2)
        self.assertIn("talk(attended)", run("doctor").stdout)
        self.assertEqual(run("time", "start", "talk").returncode, 0)


if __name__ == "__main__":
    unittest.main()


class BuiltinCycleTest(TempRoot):
    def test_core_declares_the_cycle_core_before_any_extension(self):
        reg = Registry()
        self.assertEqual([c.id for c in reg.cycles], ["core"])
        core = reg.cycles[0]
        self.assertTrue(core.builtin)
        self.assertEqual([(s.name, s.kind, s.trigger) for s in core.steps], [("talk", "attended", "manual"), ("work", "autonomous", "manual")])

    def test_time_is_counted_with_no_extension_at_all(self):
        ctx = self.ctx("2026-11-30T09:00:00" + TZ)
        reg = Registry()
        self.assertEqual(ut.run(ctx, reg, "start", "talk").code, 0)
        self.assertEqual(ut.run(ctx, reg, "call", "work").code, 0)

    def test_an_extension_may_declare_talk_and_work_with_the_same_kind_but_not_another_kind(self):
        reg = Registry()
        reg.add_cycle(talk_work())
        with self.assertRaises(ValueError) as caught:
            reg.add_cycle(Cycle("bad", [Step("talk", "autonomous")]))
        self.assertIn("talk", str(caught.exception))
        with self.assertRaises(ValueError):
            reg.add_cycle(Cycle("bad2", [Step("work", "attended")]))

    def test_the_cycle_id_core_is_reserved(self):
        with self.assertRaises(ValueError):
            Registry().add_cycle(Cycle("core", [Step("other", "attended")]))

    def test_cycle_list_marks_the_builtin_cycle(self):
        import io, contextlib
        from release_ops import cli
        reg = Registry()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli._cycle(reg, type("A", (), {"cycle_cmd": "list"})())
        self.assertEqual(out.getvalue().strip(), "core\ttalk(attended) -> work(autonomous)\tbuilt-in")


class CheckupTest(TempRoot):
    def run_cli(self, *args):
        env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PATH": "/usr/bin:/bin"}
        return subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), *args], cwd=self.cwd, env=env, capture_output=True, text=True)

    def test_doctor_is_a_quiet_alias_with_the_same_output(self):
        a, b = self.run_cli("checkup"), self.run_cli("doctor")
        self.assertEqual(a.returncode, 0)
        self.assertEqual(a.stdout, b.stdout)
        self.assertEqual(b.stderr, "")

    def test_checkup_always_shows_the_count_of_code_loaded_without_approval(self):
        self.assertIn("code loaded without approval: 0", self.run_cli("checkup").stdout)
        pkg = self.root / "plug"
        pkg.mkdir()
        (pkg / "free_ext.py").write_text("def register(r):\n    pass\n", encoding="utf-8")
        self.settings["extensions"] = ["free_ext"]
        self.write_settings()
        env = {"PYTHONPATH": "%s:%s" % (Path(__file__).resolve().parents[1] / "src", pkg), "PATH": "/usr/bin:/bin"}
        out = subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), "checkup"], cwd=self.cwd, env=env, capture_output=True, text=True).stdout
        self.assertIn("code loaded without approval: 1  (free_ext)", out)
