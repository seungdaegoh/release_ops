"""Vertical slice (PLAN P1-7): one person continues the same work on two devices and the personal limit changes mid-week.
Checks: the work history continues, the same run reported by two devices is counted once, and every decision records
which settings it used."""
import contextlib
import io
import json
import unittest

from release_ops.ledger import gate, ledger as led, usage
from release_ops.ledger.events import make_event
from release_ops.work import record as wr
from tests.helpers import TZ, TempRoot, at
from tests.test_extensions import FakeSource


class TwoDevicesTest(TempRoot):
    def test_scenario(self):
        reg = self.registry()
        turn = make_event("turn:abc", at("2026-11-30T10:00:00" + TZ), tokens=40_000_000, execution_hours=0.5, source="session")
        reg.add_usage_source(FakeSource("device-a", [turn]))
        reg.add_usage_source(FakeSource("device-b", [turn]))            # the same run seen from the second device
        # work started on device A, continued on device B: same state folder, same work_id, running segments in order
        ctx = self.ctx("2026-11-30T09:00:00" + TZ)
        store = wr.Store(ctx, reg, id_factory=lambda: "0001")
        wid = "W-20261130-090000-0001"
        store.append(wid, {"event_type": "start", "at": "2026-11-30T09:00:00+09:00", "entrypoint": "chat", "title": "", "task_ids": [], "parent_work_id": None})
        store.append(wid, {"event_type": "pause", "at": "2026-11-30T09:30:00+09:00", "reason": "switch device"})
        store.append(wid, {"event_type": "resume", "at": "2026-11-30T09:40:00+09:00"})
        store.append(wid, {"event_type": "finish", "at": "2026-11-30T10:10:00+09:00", "outcome": "completed", "note": "", "report_paths": []})
        wr.account_safely(store, wid, at("2026-11-30T10:10:00" + TZ))
        self.assertEqual(len(store.load(wid)["segments"]), 2)                # one history across both devices
        ledger, report = usage.sync(self.ctx("2026-11-30T10:30:00" + TZ), reg)
        self.assertEqual(ledger["actual"]["tokens"], 40_000_000)             # reported twice, counted once
        self.assertEqual([r["recorded"] for r in report], [1, 0])
        # decision 1 under the personal limit of 100M tokens, decision 2 after the limit drops to 50M the same week
        d1 = gate.evaluate(self.ctx("2026-11-30T10:31:00" + TZ), [10_000_000], collection=report)
        lowered = [("server", {"limits": {"tokens_m": 50}})]
        d2 = gate.evaluate(self.ctx("2026-11-30T10:32:00" + TZ, layers=lowered), [10_000_000], collection=report)
        self.assertEqual((d1["allowed"], d2["allowed"]), (True, False))      # 40 + 20 expected > 50
        lines = [json.loads(l) for l in gate.decisions_path(self.ctx()).read_text(encoding="utf-8").splitlines()]
        self.assertEqual([l["limits"]["tokens"] for l in lines], [100_000_000, 50_000_000])
        self.assertEqual([[s[0] for s in l["config_sources"]] for l in lines],
                         [["defaults", "legacy settings"], ["defaults", "legacy settings", "server"]])


if __name__ == "__main__":
    unittest.main()
