import json
import unittest

from release_ops.ledger import gate, ledger as led
from release_ops.ledger.events import make_event
from tests.helpers import TZ, TempRoot, at


def usage(i, tokens, hours, when):
    return make_event(i, at(when), tokens=tokens, execution_hours=hours, source="t")


class LedgerTest(TempRoot):
    def test_week_boundary_and_idempotent_replay(self):
        steps = [("2026-11-28T12:00:00" + TZ, usage("e1", 1000, 1.0, "2026-11-28T11:00:00" + TZ)),
                 ("2026-11-29T05:59:00" + TZ, usage("e2", 500, 0.5, "2026-11-29T05:30:00" + TZ)),
                 ("2026-11-29T05:59:30" + TZ, usage("e2", 500, 0.5, "2026-11-29T05:30:00" + TZ)),   # replay: not added twice
                 ("2026-11-29T06:00:00" + TZ, usage("e3", 200, 0.25, "2026-11-29T06:00:00" + TZ))]
        seen = []
        for now, u in steps:
            ledger = led.write_ledger(self.ctx(now), u)
            seen.append((ledger["actual"], len(ledger["history"])))
        self.assertEqual(seen[1][0], {"tokens": 1500, "execution_hours": 1.5})
        self.assertEqual(seen[2][0], {"tokens": 1500, "execution_hours": 1.5})
        self.assertEqual(seen[3], ({"tokens": 200, "execution_hours": 0.25}, 1))     # new week at Sunday 06:00

    def test_same_id_with_other_numbers_is_refused(self):
        ctx = self.ctx()
        led.write_ledger(ctx, usage("e1", 1, 1, "2026-11-29T09:00:00" + TZ))
        with self.assertRaises(ValueError):
            led.write_ledger(ctx, usage("e1", 2, 1, "2026-11-29T09:00:00" + TZ))

    def test_legacy_transcript_replay_keeps_the_original_event(self):
        ctx = self.ctx()
        old = usage("turn:p1", 35, 0.25, "2026-11-29T09:00:00" + TZ)
        old.update(source="ops/session_usage.py:s1", basis="measured_session_transcript", tokens_known=True, cache_read_tokens=12)
        led.write_ledger(ctx, old)
        replay = dict(old, source="release_ops_ext.claude_code:s1", spans=[["2026-11-29T08:45:00" + TZ, "2026-11-29T09:00:00" + TZ]], span_basis="measured")
        self.assertEqual(led.write_ledger(ctx, replay)["events"], [old])
        with self.assertRaises(ValueError):
            led.write_ledger(ctx, dict(replay, tokens=36))

    def test_unknown_ledger_version_is_preserved(self):
        ctx = self.ctx()
        path = led.ledger_path(ctx)
        path.parent.mkdir(parents=True)
        original = '{"schema_version": 99, "events": []}\n'
        path.write_text(original)
        with self.assertRaisesRegex(ValueError, "schema_version"):
            led.write_ledger(ctx)
        self.assertEqual(path.read_text(), original)

    def test_bad_usage_is_refused(self):
        ctx = self.ctx()
        for bad in (usage("x", -1, 0, "2026-11-29T09:00:00" + TZ), {"id": "y", "tokens": 1, "execution_hours": 0, "at": "2026-11-29T09:00:00", "source": "t"}):
            with self.assertRaises(ValueError):
                led.write_ledger(ctx, bad)

    def test_reads_an_original_v2_ledger_unchanged(self):
        ctx = self.ctx()
        path = led.ledger_path(ctx)
        path.parent.mkdir(parents=True)
        old = {"schema_version": 2, "week_start": "2026-11-29T06:00:00+09:00", "next_reset": "2026-12-06T06:00:00+09:00",
               "actual": {"tokens": 10, "execution_hours": 1.0}, "reservations": [{"tokens": 5}],
               "events": [{"id": "a", "tokens": 10, "execution_hours": 1.0, "at": "2026-11-29T07:00:00+09:00", "source": "old"}],
               "history": [], "limits": {"tokens": 1}, "policy_version": "old"}
        path.write_text(json.dumps(old), encoding="utf-8")
        new = led.write_ledger(ctx, usage("b", 1, 0, "2026-11-29T09:00:00" + TZ))
        self.assertEqual(new["actual"]["tokens"], 11)
        self.assertEqual(new["reservations"], [{"tokens": 5}])
        self.assertEqual(new["policy_version"], "t1")


class GateTest(TempRoot):
    base = {"mode": "autonomous", "limits": {"tokens": 1000, "execution_hours": 10}}

    def led(self, tokens=0, hours=0):
        return {"actual": {"tokens": tokens, "execution_hours": hours}, "reservations": []}

    def test_decide_cases(self):
        self.assertTrue(gate.decide(self.base, self.led(10, 1), [100, 200])["allowed"])
        r = gate.decide(self.base, self.led(900, 1), [100])
        self.assertEqual((r["allowed"], r["blocked_by"]), (False, ["tokens_week"]))
        self.assertEqual(gate.decide(self.base, self.led(10, 60), [100], hours_used=1.0)["allowed"], True)   # B judged
        self.assertEqual(gate.decide(self.base, self.led(10, 60), [100])["blocked_by"], ["hours_week"])      # A fallback
        self.assertEqual(gate.decide(self.base, self.led(), [])["reason"], "no_samples")
        unset = {"mode": "autonomous", "limits": {"tokens": None, "execution_hours": None}}
        self.assertTrue(gate.decide(unset, self.led(10**12), [10**9])["allowed"])      # a null token limit never blocks
        self.assertTrue(gate.decide(unset, self.led(), [])["allowed"])                 # nothing to estimate against
        day_only = dict(unset, daily_limits={"tokens": 300, "execution_hours": None})
        self.assertEqual(gate.decide(day_only, self.led(), [])["reason"], "no_samples")
        self.assertEqual(gate.decide(day_only, self.led(), [200], day_used=(0, 0))["blocked_by"], ["tokens_day"])
        self.assertEqual(gate.decide({"mode": "paused", "limits": self.base["limits"]}, self.led(), [1])["blocked_by"], ["mode"])

    def test_reservations_reduce_what_is_left(self):
        ledger = self.led(0)
        ledger["reservations"] = [{"tokens": 950}]
        self.assertFalse(gate.decide(self.base, ledger, [100])["allowed"])

    def test_daily_limits(self):
        cfg = dict(self.base, daily_limits={"tokens": 300, "execution_hours": 2})
        self.assertTrue(gate.decide(cfg, self.led(), [100], day_used=(0, 0))["allowed"])
        self.assertEqual(gate.decide(cfg, self.led(), [100], day_used=(150, 0))["blocked_by"], ["tokens_day"])
        self.assertEqual(gate.decide(cfg, self.led(), [10], day_used=(0, 2.5))["blocked_by"], ["hours_day"])

    def test_evaluate_writes_a_decision_log_with_the_settings_in_force(self):
        ctx = self.ctx()
        result = gate.evaluate(ctx, [100])
        self.assertTrue(result["allowed"])
        line = json.loads(gate.decisions_path(ctx).read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual((line["allowed"], line["policy_version"], line["limits"]["tokens"]), (True, "t1", 100_000_000))
        self.assertEqual(line["config_sources"][1][0], "legacy settings")

    def test_daily_window_follows_the_reset_time(self):
        self.settings["daily_limits"] = {"tokens": 100}
        ctx = self.ctx("2026-11-30T05:00:00" + TZ)          # still the day that began 11-29 06:00
        led.write_ledger(ctx, usage("d1", 90, 0, "2026-11-29T20:00:00" + TZ))
        self.assertEqual(gate.evaluate(ctx, [10])["blocked_by"], ["tokens_day"])
        ctx2 = self.ctx("2026-11-30T07:00:00" + TZ)         # next day: the 90 no longer counts
        self.assertTrue(gate.evaluate(ctx2, [10])["allowed"])


if __name__ == "__main__":
    unittest.main()
