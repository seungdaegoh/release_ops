from release_ops.ext.api import Cycle, Step
from release_ops.ext.registry import Registry
from release_ops.supervisor.service import begin_step, finish_step, gate_ai_call, save_plan_item
from tests.helpers import TempRoot


class Source:
    name = "product"

    def collect(self, ctx, since, until):
        from release_ops.ext.api import CollectResult
        return CollectResult(events=[], ok=True, last_success=until, covered=(since, until))

    def samples(self, ctx, module):
        return [120]


class SupervisorServiceTest(TempRoot):
    def setup_registry(self):
        registry = self.registry()
        registry.add_cycle(Cycle("test", (Step("talk", "attended"), Step("execute", "autonomous"))))
        registry.add_usage_source(Source())
        return registry

    def test_step_time_behavior_uses_the_declared_kind(self):
        ctx = self.ctx()
        registry = self.setup_registry()
        started = begin_step(ctx, registry, "talk")
        self.assertEqual(started.code, 0)
        self.assertEqual(finish_step(ctx, registry, "talk").code, 0)
        called = begin_step(ctx, registry, "execute")
        self.assertEqual(called.code, 0)
        self.assertEqual(finish_step(ctx, registry, "execute").code, 0)

    def test_core_does_not_guess_an_undeclared_step_kind(self):
        with self.assertRaisesRegex(ValueError, "not declared"):
            begin_step(self.ctx(), self.registry(), "unknown")

    def test_gate_collects_usage_automatically_before_call(self):
        self.settings["limits"]["tokens_m"] = 0.0001
        self.write_settings()
        result = gate_ai_call(self.ctx(), self.setup_registry(), "coding")
        self.assertFalse(result["allowed"])
        self.assertEqual(result["expected_tokens"], 240)  # Core uses its configured average-times-two estimate

    def test_plan_item_save_updates_structured_store_and_view(self):
        ctx = self.ctx()
        saved, view = save_plan_item(ctx, {"id": "T-1", "title": "Plan", "status": "planned", "acceptance": ["done"]})
        self.assertEqual(saved["revision"], 1)
        self.assertTrue(view["written"])
        self.assertTrue((ctx.root / "todo.md").is_file())
