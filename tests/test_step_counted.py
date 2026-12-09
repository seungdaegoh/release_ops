"""The hook step.counted: emitted once per start/call, always with the same payload shape."""
from release_ops.ext.api import Cycle, Step
from release_ops.ext.registry import Registry
from release_ops.ledger import user_time as ut
from release_ops.supervisor.service import begin_step
from tests.helpers import TZ, TempRoot


class Inactive:
    def is_active(self, ctx):
        return False, "paused for the test"


class StepCountedTest(TempRoot):
    def registry_with_probe(self):
        registry = Registry()
        seen = []
        registry.on("step.counted", lambda event, ctx, payload: seen.append(dict(payload)))
        return registry, seen

    def test_one_event_per_start_and_per_call(self):
        ctx, (registry, seen) = self.ctx("2026-11-30T09:00:00" + TZ), self.registry_with_probe()
        ut.run(ctx, registry, "start", "talk", mode="chat")
        ut.run(ctx, registry, "call", "work")
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0], {"step": "talk", "kind": "attended", "action": "start", "mode": "chat", "active": True})
        self.assertEqual(seen[1], {"step": "work", "kind": "autonomous", "action": "call", "mode": None, "active": True})

    def test_begin_step_does_not_emit_a_second_time(self):
        ctx, (registry, seen) = self.ctx("2026-11-30T09:00:00" + TZ), self.registry_with_probe()
        begin_step(ctx, registry, "talk")
        self.assertEqual(len(seen), 1)

    def test_nothing_is_emitted_for_stop_check_or_an_invalid_step(self):
        ctx, (registry, seen) = self.ctx("2026-11-30T09:00:00" + TZ), self.registry_with_probe()
        ut.run(ctx, registry, "check", "talk")
        ut.run(ctx, registry, "stop", "talk")
        ut.run(ctx, registry, "start", "nonsense")
        self.assertEqual(seen, [])

    def test_an_inactive_check_still_reports_with_active_false(self):
        ctx, (registry, seen) = self.ctx("2026-11-30T09:00:00" + TZ), self.registry_with_probe()
        registry.add_activation_check(Inactive())
        ut.run(ctx, registry, "start", "talk")
        self.assertEqual(seen, [{"step": "talk", "kind": "attended", "action": "start", "mode": None, "active": False}])
