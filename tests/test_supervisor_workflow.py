
import unittest
from release_ops.ext.api import Cycle, Step
from release_ops.ext.registry import Registry
from release_ops.supervisor.workflow import present_completed_run, route_request, step_kind


class SupervisorWorkflowTest(unittest.TestCase):
    def test_routes_retries_to_the_requested_internal_workflow(self):
        assert route_request("retry", "run") == ("run", "wrap-up-run")
        assert route_request("retry", "plan") == ("review-plan",)
        assert route_request("retry", "problem") == ("solve-problem", "wrap-up-run")

    def test_retry_requires_a_specific_target_and_does_not_replay_cycle(self):
        with self.assertRaisesRegex(ValueError, "retry requires target"):
            route_request("retry")

    def test_registry_cycle_step_kind_is_not_inferred_when_missing(self):
        registry = Registry()
        registry.add_cycle(Cycle("example", (Step("talk", "attended"), Step("do", "autonomous"))))
        assert step_kind(registry, "talk") == "attended"
        assert step_kind(registry, "do") == "autonomous"
        assert step_kind(registry, "unknown") is None

    def test_completed_status_is_presented_before_report(self):
        seen = []
        present_completed_run({}, lambda result: seen.append("status"), lambda result: seen.append("report"))
        assert seen == ["status", "report"]


if __name__ == "__main__":
    unittest.main()
