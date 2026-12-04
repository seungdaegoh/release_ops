import itertools
import unittest
from datetime import datetime

from release_ops.ledger import ai_time, ledger as led
from release_ops.ledger.events import make_event
from release_ops.work import record as wr
from tests.helpers import TZ, TempRoot, at


def d(text):
    return datetime.fromisoformat(text + TZ)


class SpanMathTest(unittest.TestCase):
    def test_merge_subtract_clip(self):
        a, b, c, e = d("2026-11-30T10:00:00"), d("2026-11-30T10:30:00"), d("2026-11-30T11:00:00"), d("2026-11-30T12:00:00")
        self.assertEqual(ai_time.merge([(a, c), (b, e)]), [(a, e)])
        self.assertEqual(ai_time.merge([(a, b), (c, e)]), [(a, b), (c, e)])
        self.assertEqual(ai_time.subtract([(a, e)], [(b, c)]), [(a, b), (c, e)])
        self.assertEqual(ai_time.clip([(a, e)], b, c), [(b, c)])


class AiTimeTest(TempRoot):
    def rec(self, i, hours, when, spans=None, **kw):
        ev = make_event(i, at(when), tokens=0, execution_hours=hours, source="t", spans=spans, span_basis="measured" if spans else None, **kw)
        return led.write_ledger(self.ctx("2026-11-30T12:00:00" + TZ), ev)

    def times(self, registry=None, now="2026-11-30T12:00:00" + TZ):
        return ai_time.compute(self.ctx(now), registry)

    def test_two_overlapping_estimated_records_a_is_sum_b_is_union(self):
        self.rec("a1", 40 / 60, "2026-11-30T10:40:00" + TZ)
        self.rec("a2", 40 / 60, "2026-11-30T10:40:00" + TZ)
        w = self.times()["week"]
        self.assertAlmostEqual(w["a"], 80 / 60, places=6)
        self.assertAlmostEqual(w["b"], 40 / 60, places=6)
        self.assertAlmostEqual(w["parallel"], 2.0, places=6)
        self.assertEqual((w["events"], w["estimated"], w["measured"]), (2, 2, 0))

    def test_stored_spans_are_measured_and_need_no_source(self):
        spans = [(d("2026-11-30T10:00:00"), d("2026-11-30T10:20:00")), (d("2026-11-30T10:40:00"), d("2026-11-30T11:00:00"))]
        self.rec("m1", 40 / 60, "2026-11-30T11:00:00" + TZ, spans=spans)
        self.rec("m2", 0.5, "2026-11-30T10:30:00" + TZ, spans=[(d("2026-11-30T10:00:00"), d("2026-11-30T10:30:00"))])
        w = self.times()["week"]
        self.assertEqual((w["estimated"], w["measured"]), (0, 2))
        # union: 10:00-10:30 and 10:40-11:00 = 50 minutes; sum = 70 minutes
        self.assertAlmostEqual(w["b"], 50 / 60, places=6)
        self.assertAlmostEqual(w["a"], 70 / 60, places=6)

    def test_day_window_follows_the_reset_time(self):
        self.rec("e1", 1.0, "2026-11-29T20:00:00" + TZ)                    # day that began 11-29 06:00
        self.rec("e2", 0.5, "2026-11-30T09:00:00" + TZ)                    # day that began 11-30 06:00
        t = self.times()
        self.assertAlmostEqual(t["week"]["a"], 1.5, places=6)
        self.assertAlmostEqual(t["day"]["a"], 0.5, places=6)
        self.assertTrue(t["day"]["start"].startswith("2026-11-30T06:00"))

    def test_work_event_is_resolved_from_the_work_record_and_exclusions_are_cut(self):
        reg = self.registry()
        store = wr.Store(self.ctx("2026-11-30T09:00:00" + TZ), reg, id_factory=lambda: "0001")
        wid = "W-20261130-090000-0001"
        store.append(wid, {"event_type": "start", "at": "2026-11-30T09:00:00+09:00", "entrypoint": "x", "title": "", "task_ids": [], "parent_work_id": None})
        store.append(wid, {"event_type": "finish", "at": "2026-11-30T10:00:00+09:00", "outcome": "completed", "note": "", "report_paths": []})
        legacy = make_event("work:%s:20261129" % wid, at("2026-11-30T10:00:00" + TZ), execution_hours=0.75, source="old", tokens_known=False,
                            basis="measured_work_record")        # an older event without stored spans
        led.write_ledger(self.ctx("2026-11-30T12:00:00" + TZ), legacy)

        class Local:
            name = "local"
            def spans(self, ctx, low, high):
                return [(d("2026-11-30T09:15:00"), d("2026-11-30T09:30:00"), "exclude")]
        reg.add_span_source(Local())
        w = self.times(reg)["week"]
        self.assertEqual(w["estimated"], 0)
        self.assertAlmostEqual(w["b"], 0.75, places=6)                  # 60 min of clock minus 15 min excluded

    def test_b_is_never_above_a(self):
        self.rec("x", 0.1, "2026-11-30T10:00:00" + TZ, spans=[(d("2026-11-30T09:00:00"), d("2026-11-30T10:00:00"))])
        w = self.times()["week"]
        self.assertLessEqual(w["b"], w["a"])

    def test_gate_judges_hours_on_b_and_logs_both(self):
        from release_ops.ledger import gate
        self.settings["limits"] = {"tokens": 10**9, "execution_hours": 1.0}
        self.rec("a1", 0.8, "2026-11-30T10:40:00" + TZ)
        self.rec("a2", 0.8, "2026-11-30T10:40:00" + TZ)                    # A = 1.6 (over 1.0), B = 0.8 (under)
        ctx = self.ctx("2026-11-30T12:00:00" + TZ)
        r = gate.evaluate(ctx, [10])
        self.assertTrue(r["allowed"])
        import json
        line = json.loads(gate.decisions_path(ctx).read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(line["hours_basis"], "B")
        self.assertAlmostEqual(line["ai_time"]["week"]["a"], 1.6, places=6)


if __name__ == "__main__":
    unittest.main()
