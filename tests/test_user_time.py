import json
import unittest

from release_ops.ledger import user_time as ut
from tests.helpers import TZ, TempRoot


class WatchedNote:
    name = "note"

    def __init__(self, path):
        self.path = path

    def paths(self, ctx):
        return [self.path]


class UserTimeTest(TempRoot):
    def setUp(self):
        super().setUp()
        self.settings["user_time"] = {"daily_minutes": 40, "weekly_minutes": 180, "warn_before_minutes": 10,
                                      "attended": ["review"], "autonomous": ["batch"], "manual_only": ["chat"]}
        self.reg = self.registry()

    def run_cmd(self, cmd, step=None, now="2026-11-30T09:00:00" + TZ, **kw):
        r = ut.run(self.ctx(now), self.reg, cmd, step, **kw)
        return r.code, "\n".join(r.out), "\n".join(r.err)

    def test_session_records_minutes_and_status(self):
        self.assertEqual(self.run_cmd("start", "review")[0], 0)
        code, out, _ = self.run_cmd("stop", "review", now="2026-11-30T09:20:00" + TZ)
        self.assertEqual((code, out), (0, "recorded 20.0 minutes"))
        status = json.loads(self.run_cmd("status", now="2026-11-30T09:30:00" + TZ)[1])
        self.assertEqual(status["used_minutes"], {"day": 21.0, "week": 21.0})          # 20 + 1 call minute

    def test_near_limit_then_ack_then_limit(self):
        self.run_cmd("add", "chat", minutes=32)
        self.assertEqual(self.run_cmd("start", "review", now="2026-11-30T10:00:00" + TZ)[0], ut.EXIT_NEAR)
        self.assertEqual(self.run_cmd("ack", now="2026-11-30T10:01:00" + TZ)[1], "acknowledged 1 warning(s)")
        self.assertEqual(self.run_cmd("start", "review", now="2026-11-30T10:02:00" + TZ)[0], 0)
        code, out, _ = self.run_cmd("check", "review", now="2026-11-30T10:20:00" + TZ)     # 32 + 1 + 18 min open session >= 40
        self.assertEqual(code, ut.EXIT_LIMIT)
        self.assertIn("reopens at 12-01 06:00", out)

    def test_no_limits_record_but_never_block(self):
        self.settings["user_time"].update(daily_minutes=None, weekly_minutes=None)
        self.run_cmd("add", "chat", minutes=500)
        self.assertEqual(self.run_cmd("start", "review", now="2026-11-30T10:00:00" + TZ)[0], 0)

    def test_cooldown_blocks_then_grants_one_temporary_run(self):
        self.settings["user_time"]["block_cooldown_minutes"] = 60
        self.run_cmd("add", "chat", minutes=45)
        code, out, _ = self.run_cmd("start", "review", now="2026-11-30T10:00:00" + TZ)
        self.assertEqual(code, ut.EXIT_LIMIT)
        self.assertIn("T = 11-30 10:00", out)
        self.assertIn("after 11-30 11:00", out)
        block = self.ctx().state_dir / "user-time" / "limit-block.json"
        self.assertFalse(json.loads(block.read_text())["granted"])
        code, out, _ = self.run_cmd("start", "review", now="2026-11-30T10:30:00" + TZ)      # inside the cooldown: same T
        self.assertEqual(code, ut.EXIT_LIMIT)
        self.assertIn("T = 11-30 10:00", out)
        code, out, _ = self.run_cmd("start", "review", now="2026-11-30T11:00:00" + TZ)      # first start after it runs
        self.assertEqual(code, 0)
        self.assertIn("runs temporarily", out)
        self.assertEqual(self.run_cmd("check", "review", now="2026-11-30T11:10:00" + TZ)[0], 0)   # a granted run is not stopped
        self.run_cmd("stop", "review", now="2026-11-30T11:20:00" + TZ)
        self.assertFalse(block.exists())
        self.assertEqual(self.run_cmd("start", "review", now="2026-11-30T11:30:00" + TZ)[0], ut.EXIT_LIMIT)   # judged again

    def test_without_cooldown_nothing_is_written(self):
        self.run_cmd("add", "chat", minutes=45)
        self.assertEqual(self.run_cmd("start", "review", now="2026-11-30T10:00:00" + TZ)[0], ut.EXIT_LIMIT)
        self.assertFalse((self.ctx().state_dir / "user-time" / "limit-block.json").exists())

    def test_day_resets_at_the_reset_time(self):
        self.run_cmd("add", "chat", minutes=45)
        self.assertEqual(self.run_cmd("start", "review", now="2026-11-30T10:00:00" + TZ)[0], ut.EXIT_LIMIT)
        self.assertEqual(self.run_cmd("start", "review", now="2026-12-01T06:00:00" + TZ)[0], 0)      # new day, same week

    def test_invalid_step_and_unstopped_session(self):
        self.assertEqual(self.run_cmd("start", "nope")[0], 1)
        self.assertEqual(self.run_cmd("call", "review")[0], 1)               # review is attended, not autonomous
        self.run_cmd("start", "review")
        self.run_cmd("start", "review", now="2026-11-30T09:50:00" + TZ)      # the first was never stopped: 0 minutes
        events = json.loads((self.ctx().state_dir / "user-time" / "ledger.json").read_text())["events"]
        self.assertEqual([e["stale"] for e in events if e["mode"] is None], [True])

    def test_watched_file_change_is_charged_once(self):
        note = self.root / "note.txt"
        note.write_text("v1")
        self.reg.add_watched_file(WatchedNote(note))
        self.run_cmd("start", "review")
        self.run_cmd("stop", "review", now="2026-11-30T09:05:00" + TZ)       # seals v1
        note.write_text("v2")
        code, _, err = self.run_cmd("start", "review", now="2026-11-30T09:10:00" + TZ)
        self.assertIn("10 min charged", err)
        self.run_cmd("stop", "review", now="2026-11-30T09:11:00" + TZ)
        self.assertNotIn("charged", self.run_cmd("start", "review", now="2026-11-30T09:20:00" + TZ)[2])

    def test_inactive_workspace_records_nothing(self):
        class Off:
            name = "off"
            def is_active(self, ctx):
                return False, "not loaded"
        self.reg.add_activation_check(Off())
        self.assertEqual(self.run_cmd("start", "review")[0], 0)
        self.assertIn("inactive", self.run_cmd("status")[1])
        self.assertFalse((self.ctx().state_dir / "user-time" / "ledger.json").exists())

    def test_wait_is_idempotent_by_event_id(self):
        ctx = self.ctx()
        self.assertTrue(ut.add_wait(ctx, "chat", 10, "wait:W-1", "n"))
        self.assertFalse(ut.add_wait(ctx, "chat", 10, "wait:W-1", "n"))

    def test_work_accounted_hook_feeds_user_time_when_configured(self):
        from release_ops.core.config import load_config
        from release_ops.ext.loader import load_extensions
        self.settings["user_time"]["wait_step"] = "chat"
        self.write_settings()
        reg = load_extensions(load_config(self.root, cwd=self.cwd, environ={}))
        failed = reg.emit("work.accounted", self.ctx(), {"work_id": "W-1", "wait_minutes": 7, "event_id": "wait:W-1"})
        self.assertEqual(failed, 0)
        events = json.loads((self.ctx().state_dir / "user-time" / "ledger.json").read_text())["events"]
        self.assertEqual([(e["skill"], e["minutes"]) for e in events], [("chat", 7)])


if __name__ == "__main__":
    unittest.main()
