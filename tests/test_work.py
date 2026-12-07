import contextlib
import io
import itertools
import json
import unittest
from argparse import Namespace

from release_ops.ledger import ledger as led
from release_ops.work import record as wr
from tests.helpers import TZ, TempRoot


class WorkTest(TempRoot):
    def setUp(self):
        super().setUp()
        self.settings["work"] = {"wait_entrypoints": ["chat"], "wait_cap_minutes": 10, "excluded_entrypoints": ["quiet"]}
        self.seq = itertools.count(1)
        self.waits = []
        self.reg = self.registry()
        self.reg.on("work.accounted", lambda event, ctx, payload: self.waits.append(payload))

    def run_cmd(self, *argv, now="2026-11-29T10:00:00" + TZ, registry=None):
        import argparse
        ap = argparse.ArgumentParser()
        ap.add_argument("--x")
        sub = ap.add_subparsers(dest="work_cmd", required=True)
        wr.add_arguments(sub)
        args = ap.parse_args(list(argv))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = wr.run(self.ctx(now), registry or self.reg, args, id_factory=lambda: "%04x" % next(self.seq))
        return code, out.getvalue().strip(), err.getvalue().strip()

    def start(self, entry="chat", *extra, now="2026-11-29T10:00:00" + TZ):
        code, out, err = self.run_cmd("start", entry, *extra, now=now)
        self.assertEqual(code, 0, err)
        return out.splitlines()[0]

    def ledger(self):
        return led.read_ledger(led.ledger_path(self.ctx()))

    def chat_with_pause(self):
        wid = self.start()
        self.run_cmd("pause", wid, "--reason", "wait", now="2026-11-29T10:30:00" + TZ)
        self.run_cmd("resume", wid, now="2026-11-29T10:50:00" + TZ)
        code, out, err = self.run_cmd("finish", wid, now="2026-11-29T11:00:00" + TZ)
        self.assertEqual(code, 0, err)
        return wid

    def test_start_is_idempotent_for_an_open_twin_and_new_forces_another(self):
        a = self.start()
        self.assertEqual(self.start(), a)
        self.assertNotEqual(self.start("chat", "--new"), a)

    def test_excluded_entrypoint_is_not_recorded_without_force(self):
        code, out, _ = self.run_cmd("start", "quiet")
        self.assertIn("not recorded", out)
        self.assertEqual(self.run_cmd("list", "--all")[1], "")

    def test_finish_accounts_hours_without_tokens_and_announces_the_wait_once(self):
        wid = self.chat_with_pause()
        ledger = self.ledger()
        self.assertAlmostEqual(ledger["actual"]["execution_hours"], 40 / 60, places=4)   # 30 + 10 min, the pause is excluded
        self.assertEqual(ledger["actual"]["tokens"], 0)
        e = ledger["events"][0]
        self.assertEqual((e["id"], e["tokens_known"], e["basis"], e["span_basis"]), ("work:%s:20261129" % wid, False, "measured_work_record", "measured"))
        self.assertEqual(len(e["spans"]), 2)
        self.assertEqual([(w["wait_minutes"], w["event_id"]) for w in self.waits], [(10.0, "wait:%s" % wid)])   # the 20 min wait is capped
        self.run_cmd("finish", wid, now="2026-11-29T11:05:00" + TZ)
        self.run_cmd("account", "--apply", now="2026-11-29T11:06:00" + TZ)
        self.assertEqual(len(self.ledger()["events"]), 1)
        self.assertEqual(len(self.waits), 1)

    def test_a_failing_required_hook_leaves_the_work_unaccounted_and_a_retry_does_not_double_count(self):
        broken = self.registry()
        def boom(event, ctx, payload):
            raise RuntimeError("down")
        broken.on("work.accounted", boom)
        wid = self.start()
        self.run_cmd("pause", wid, now="2026-11-29T10:30:00" + TZ, registry=broken)
        self.run_cmd("resume", wid, now="2026-11-29T10:50:00" + TZ, registry=broken)
        code, _, err = self.run_cmd("finish", wid, now="2026-11-29T11:00:00" + TZ, registry=broken)
        self.assertEqual(code, 1)
        self.assertIn("not fully accounted", err)
        self.assertEqual(len(self.ledger()["events"]), 1)                       # hours were recorded
        code, out, _ = self.run_cmd("account", "--apply", now="2026-11-29T11:10:00" + TZ)          # healthy registry
        self.assertEqual(code, 0)
        self.assertEqual(len(self.ledger()["events"]), 1)                       # same id: not added twice
        self.assertEqual(len(self.waits), 1)
        self.assertEqual(self.run_cmd("account", "--apply")[1], "nothing to account")

    def test_work_crossing_the_week_boundary_is_split(self):
        led.write_ledger(self.ctx("2026-11-29T05:00:00" + TZ))           # the ledger already knows the earlier week
        wid = self.start(now="2026-11-29T05:00:00" + TZ)
        self.run_cmd("finish", wid, now="2026-11-29T07:00:00" + TZ)
        ledger = self.ledger()
        self.assertEqual(len(ledger["history"]), 1)
        self.assertAlmostEqual(ledger["history"][0]["actual"]["execution_hours"], 1.0, places=4)
        self.assertAlmostEqual(ledger["actual"]["execution_hours"], 1.0, places=4)

    def test_deduction_provider_is_subtracted(self):
        self.reg.add_deduction(lambda ctx, state, start, end: {"2026-11-29T06:00:00+09:00": 0.25})
        wid = self.start()
        self.run_cmd("finish", wid, now="2026-11-29T11:00:00" + TZ)
        self.assertAlmostEqual(self.ledger()["actual"]["execution_hours"], 0.75, places=4)

    def test_recover_marks_stale_open_work_interrupted_and_it_is_not_accounted(self):
        wid = self.start()
        code, out, _ = self.run_cmd("recover", "--apply", now="2026-11-29T20:00:00" + TZ)
        self.assertIn("interrupted", out)
        self.assertEqual(self.run_cmd("account", "--apply", now="2026-11-29T20:01:00" + TZ)[1], "nothing to account")

    def test_finish_report_gets_the_work_id_and_with_a_template_the_measured_hours(self):
        report = self.root / "report.md"
        report.write_text("# r\nexecution_hours: 9 (guess)\n", encoding="utf-8")
        wid = self.start("chat", now="2026-11-29T10:00:00" + TZ)
        self.run_cmd("finish", wid, "--report", str(report), now="2026-11-29T11:30:00" + TZ)
        text = report.read_text(encoding="utf-8")
        self.assertIn("work_id: %s" % wid, text)
        self.assertIn("execution_hours: 9 (guess)", text)                 # off by default: the report is only given its work_id
        self.settings["work"]["report_hours_line"] = "execution_hours: %(hours)s (measured: work record)"
        wid = self.start("chat", "--new", now="2026-11-29T12:00:00" + TZ)
        events = []
        self.reg.on("work.finished", lambda e, c, payload: events.append(payload))
        self.run_cmd("pause", wid, now="2026-11-29T12:30:00" + TZ)
        self.run_cmd("resume", wid, now="2026-11-29T13:00:00" + TZ)          # the pause is not working time
        self.run_cmd("finish", wid, "--report", str(report), now="2026-11-29T13:30:00" + TZ)
        text = report.read_text(encoding="utf-8")
        self.assertIn("execution_hours: 1.0 (measured: work record)", text)   # replaced, not appended
        self.assertEqual(text.count("execution_hours"), 1)
        self.assertEqual((events[0]["elapsed_hours"], events[0]["report_paths"]), (1.0, [str(report)]))

    def test_a_finished_work_is_not_reopened(self):
        wid = self.chat_with_pause()
        self.assertEqual(self.run_cmd("resume", wid)[0], 2)
        self.assertNotEqual(self.start("chat", now="2026-11-29T12:00:00" + TZ), wid)


class ExecTest(WorkTest):
    # inherits only the fixtures; the parent's tests are not repeated
    load_tests = None

    def exec_cmd(self, command, now="2026-11-29T10:00:00" + TZ, **kw):
        import argparse
        import sys
        ap = argparse.ArgumentParser()
        sub = ap.add_subparsers(dest="work_cmd", required=True)
        wr.add_arguments(sub)
        argv, cmd = wr.split_exec(["exec", "job", "--title", "t", "--", *command])
        args = ap.parse_args(argv)
        args.command = cmd
        end = at_("2026-11-29T11:30:00" + TZ)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = wr.run(self.ctx(now), self.reg, args, id_factory=lambda: "%04x" % next(self.seq), clock=lambda: end)
        return code, out.getvalue(), err.getvalue()

    def test_exec_links_the_command_and_returns_its_exit_code(self):
        import sys
        self.settings["work"]["exec_env_aliases"] = ["OLD_WORK_ID"]
        probe = self.root / "probe.txt"
        code, out, _ = self.exec_cmd([sys.executable, "-c", "import os,sys;open(%r,'w').write(os.environ['RELEASE_OPS_WORK_ID']+' '+os.environ['OLD_WORK_ID']);sys.exit(0)" % str(probe)])
        self.assertEqual(code, 0)
        wid = probe.read_text().split()
        self.assertEqual(wid[0], wid[1])
        state = json.loads((self.ctx().state_dir / "work" / wid[0] / "state.json").read_text())
        self.assertEqual((state["status"], state["outcome"]), ("completed", "completed"))
        self.assertEqual(self.ledger()["actual"]["execution_hours"], 1.5)

    def test_failed_command_finishes_failed_and_keeps_the_code(self):
        import sys
        code, _, _ = self.exec_cmd([sys.executable, "-c", "import sys;sys.exit(7)"])
        self.assertEqual(code, 7)
        states = [json.loads(p.read_text()) for p in (self.ctx().state_dir / "work").glob("*/state.json")]
        self.assertEqual([s["outcome"] for s in states], ["failed"])

    def test_exec_needs_a_command(self):
        self.assertEqual(self.exec_cmd([])[0], wr.EXIT_BAD)


def at_(text):
    from datetime import datetime
    return datetime.fromisoformat(text)


if __name__ == "__main__":
    unittest.main()
