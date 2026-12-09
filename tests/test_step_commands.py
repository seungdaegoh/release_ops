"""`release-ops step begin|end|check`, tested as commands (subprocesses), with no extension attached."""
import json
import os
import subprocess
import sys
from pathlib import Path

from tests.helpers import TZ, TempRoot

SRC = Path(__file__).resolve().parents[1] / "src"


class StepCommandTest(TempRoot):
    def cli(self, *args, now="2026-11-30T09:00:00"):
        self.write_settings()
        env = {"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin"}
        return subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), "--now", now + TZ, *args],
                              cwd=self.cwd, env=env, capture_output=True, text=True)

    def ok(self, *args, **kw):
        result = self.cli(*args, **kw)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return json.loads(result.stdout) if result.stdout.strip().startswith("{") else result.stdout

    def minutes(self):
        return json.loads(self.cli("time", "status").stdout)["used_minutes"]["day"]

    def test_a_talk_step_counts_person_time_with_no_extension(self):
        begun = self.ok("step", "begin", "talk")
        self.assertTrue(begun["started"] and begun["work_id"].startswith("W-"))
        self.assertEqual(begun["kind"], "attended")
        ended = self.ok("step", "end", "talk", now="2026-11-30T09:30:00")
        self.assertEqual(ended["work_id"], begun["work_id"])
        self.assertTrue(ended["accounted"])
        self.assertEqual(ended["time"], "stopped")
        self.assertAlmostEqual(self.minutes(), 31.0, places=1)       # 30 minutes of session plus the 1-minute call charge
        self.assertEqual(json.loads(self.cli("work", "status", begun["work_id"]).stdout)["status"], "completed")

    def test_an_autonomous_step_links_the_plan_item_and_is_sealed(self):
        begun = self.ok("step", "begin", "work", "--task", "T-7", "--title", "do it")
        self.assertEqual(begun["kind"], "autonomous")
        state = json.loads(self.cli("work", "status", begun["work_id"]).stdout)
        self.assertEqual(state["task_ids"], ["T-7"])
        ended = self.ok("step", "end", "work", "--outcome", "completed", now="2026-11-30T10:00:00")
        self.assertEqual(ended["time"], "sealed")

    def test_an_undeclared_step_is_refused_and_starts_nothing(self):
        result = self.cli("step", "begin", "nonsense")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not declared", result.stderr)
        self.assertEqual(self.cli("work", "list").stdout.strip(), "")

    def test_a_step_declared_only_in_the_settings_is_accepted(self):
        self.settings["user_time"] = {"attended": ["my_review"]}
        self.assertEqual(self.ok("step", "begin", "my_review")["kind"], "attended")

    def test_begin_twice_reuses_the_open_work(self):
        first = self.ok("step", "begin", "talk")
        second = self.ok("step", "begin", "talk", now="2026-11-30T09:05:00")
        self.assertEqual(first["work_id"], second["work_id"])
        self.assertTrue(second["reused"])

    def test_a_reached_limit_stops_begin_with_exit_3_and_starts_no_work(self):
        self.cli("time", "add", "talk", "--minutes", "100")
        result = self.cli("step", "begin", "talk")
        self.assertEqual(result.returncode, 3)
        self.assertFalse(json.loads(result.stdout)["started"])
        self.assertEqual(self.cli("work", "list").stdout.strip(), "")

    def test_a_near_limit_asks_first_with_exit_4_and_goes_on_after_ack(self):
        self.cli("time", "add", "talk", "--minutes", "85")
        near = self.cli("step", "begin", "talk")
        self.assertEqual(near.returncode, 4)
        self.assertFalse(json.loads(near.stdout)["started"])
        self.assertEqual(self.cli("time", "ack").returncode, 0)
        self.assertTrue(self.ok("step", "begin", "talk")["started"])

    def test_two_open_works_of_one_step_need_a_work_id(self):
        self.cli("work", "start", "talk", "--new")
        self.cli("work", "start", "talk", "--new")
        self.cli("time", "start", "talk")
        result = self.cli("step", "end", "talk")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--work-id", result.stderr)

    def test_end_without_anything_open_is_an_error(self):
        self.assertEqual(self.cli("step", "end", "talk").returncode, 2)

    def test_check_shows_a_forgotten_end_and_is_clean_afterwards(self):
        self.assertEqual(self.cli("step", "check").returncode, 0)
        begun = self.ok("step", "begin", "talk")
        missed = self.cli("step", "check", now="2026-11-30T09:20:00")
        self.assertEqual(missed.returncode, 1)
        shown = json.loads(missed.stdout)
        self.assertEqual([x["step"] for x in shown["open_sessions"]], ["talk"])
        self.assertEqual(shown["open_works"][0]["work_id"], begun["work_id"])
        self.assertIn("step end talk", missed.stderr)
        self.ok("step", "end", "talk", now="2026-11-30T09:25:00")
        self.assertEqual(self.cli("step", "check").returncode, 0)

    def state_dir(self):
        line = next(l for l in self.cli("checkup").stdout.splitlines() if l.startswith("state dir:"))
        return Path(line.split(":", 1)[1].strip())

    def test_accounting_failure_closes_the_time_and_a_second_end_repeats_only_the_accounting(self):
        begun = self.ok("step", "begin", "talk")
        blocker = self.state_dir() / "autonomy"
        blocker.parent.mkdir(parents=True, exist_ok=True)
        blocker.write_text("not a directory\n", encoding="utf-8")            # the budget ledger can no longer be written
        failed = self.cli("step", "end", "talk", now="2026-11-30T09:10:00")
        self.assertEqual(failed.returncode, 1, failed.stderr)
        shown = json.loads(failed.stdout)
        self.assertEqual(shown["work_id"], begun["work_id"])
        self.assertFalse(shown["accounted"])
        self.assertEqual(shown["time"], "stopped")                            # the person's time is closed anyway
        self.assertIn("run `release-ops step end talk` again", " ".join(shown["messages"]))
        self.assertEqual(json.loads(self.cli("work", "status", begun["work_id"]).stdout)["status"], "completed")
        minutes = self.minutes()
        blocker.unlink()
        again = self.cli("step", "end", "talk", now="2026-11-30T09:12:00")
        self.assertEqual(again.returncode, 0, again.stderr)
        shown = json.loads(again.stdout)
        self.assertTrue(shown["accounted"])
        self.assertEqual(shown["time"], "no open session")
        self.assertEqual(self.minutes(), minutes)                             # nothing was counted twice

    def test_checkup_and_ledger_sync_also_warn_about_a_forgotten_end(self):
        self.ok("step", "begin", "talk")
        checkup = self.cli("checkup", now="2026-11-30T09:20:00")
        self.assertIn("open time session: step talk", checkup.stdout)
        self.assertIn("open work: W-", checkup.stdout)
        sync = self.cli("ledger", "sync", now="2026-11-30T09:20:00")
        self.assertIn("open time session: step talk", sync.stderr)
        self.ok("step", "end", "talk", now="2026-11-30T09:25:00")
        self.assertNotIn("open time session", self.cli("checkup").stdout)


class StepLinksPlanItemTest(TempRoot):
    """Found by core_checks S3: `step begin --task` said it linked the plan item, but the item's work_ids stayed empty."""
    cli = StepCommandTest.cli
    ok = StepCommandTest.ok

    def item(self, item_id):
        shown = json.loads(self.cli("plan", "show").stdout)
        return next((i for i in shown["items"] if i["id"] == item_id), None)

    def test_begin_with_a_task_adds_the_work_to_the_plan_item_once(self):
        self.ok("plan", "upsert", "--item", json.dumps({"id": "T-9", "title": "t", "status": "ready", "acceptance": ["a"]}))
        first = self.ok("step", "begin", "work", "--task", "T-9")
        again = self.ok("step", "begin", "work", "--task", "T-9")             # the open work is reused
        self.assertEqual(again["work_id"], first["work_id"])
        item = self.item("T-9")
        self.assertEqual(item["work_ids"], [first["work_id"]])
        self.assertEqual(item["revision"], 2)
        self.assertIn(first["work_id"], (self.root / "todo.md").read_text(encoding="utf-8"))      # the generated view shows it

    def test_an_unknown_task_id_still_starts_the_work_and_says_so(self):
        done = self.cli("step", "begin", "work", "--task", "T-404")
        self.assertEqual(done.returncode, 0)
        self.assertIn("T-404", done.stderr)
