"""Small gaps core_checks found: a clock that moved back, the gate decision log, and what `work recover` tells the user."""
import json
import subprocess
import sys
from pathlib import Path

from tests.helpers import TZ, TempRoot

SRC = Path(__file__).resolve().parents[1] / "src"


class CliCase(TempRoot):
    def cli(self, *args, now="2026-11-30T09:00:00" + TZ):
        self.write_settings()
        return subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), "--now", now, *args],
                              cwd=self.cwd, env={"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True)


class ClockMovedBackTest(CliCase):
    def test_a_clock_in_an_earlier_week_is_one_line_and_leaves_the_ledger(self):
        self.assertEqual(self.cli("ledger", "show", now="2026-12-07T09:00:00" + TZ).returncode, 0)
        ledger = next(self.root.rglob("budget-ledger.json"))
        before = ledger.read_bytes()
        for args in (("ledger", "show"), ("ledger", "gate", "--sample", "1"), ("status",)):
            got = self.cli(*args)
            self.assertEqual(got.returncode, 2, args)                       # 1 would read as "the gate refused"
            self.assertNotIn("Traceback", got.stderr)
            self.assertIn("Clock moved backwards", got.stderr)
        self.assertEqual(ledger.read_bytes(), before)


class DecisionLogTest(CliCase):
    def test_a_gate_decision_keeps_the_call_count_and_the_expected_tokens(self):
        self.assertEqual(self.cli("ledger", "gate", "--sample", "400", "--calls", "2").returncode, 0)
        record = json.loads(next(self.root.rglob("decisions.jsonl")).read_text().splitlines()[-1])
        self.assertEqual((record["calls"], record["expected_tokens"]), (2, 1600))


class RecoverMessageTest(CliCase):
    def test_recover_says_that_the_time_of_an_interrupted_work_is_not_counted(self):
        self.assertEqual(self.cli("work", "start", "talk").returncode, 0)
        got = self.cli("work", "recover", "--stale-hours", "2", "--apply", now="2026-11-30T12:00:00" + TZ)
        self.assertIn("marked interrupted", got.stdout)
        self.assertIn("not added to the ledger", got.stdout)
