import contextlib
import io
import json
import unittest

from release_ops import cli
from release_ops.ext.api import CollectResult
from release_ops.ledger import gate, ledger as led
from release_ops.ledger.events import make_event
from tests.helpers import TZ, TempRoot, at


class HistorySource:
    """A usage source that also keeps the call history of this machine (the optional `samples`)."""
    name = "history"

    def __init__(self, by_module=None, fail=False):
        self.by_module, self.fail = by_module or {}, fail

    def collect(self, ctx, since, until):
        return CollectResult(last_success=ctx.now)

    def samples(self, ctx, module):
        if self.fail:
            raise OSError("history folder unreadable")
        return list(self.by_module.get(module, []))


class GateCliTest(TempRoot):
    def run_gate(self, registry, *argv, now="2026-11-30T10:00:00" + TZ):
        ctx = self.ctx(now)
        args = cli.build_parser(registry).parse_args(["ledger", "gate", *argv])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli._gate(ctx, registry, args)
        text = out.getvalue()
        return code, (json.loads(text) if text.strip() else None), err.getvalue()

    def seed_measured(self, tokens=300):
        led.write_ledger(self.ctx(), make_event("m1", at("2026-11-30T09:00:00" + TZ), tokens=tokens, execution_hours=0.1,
                                                source="t", basis="measured_session"))

    def test_samples_come_from_the_call_history_of_the_module(self):
        reg = self.registry()
        reg.add_usage_source(HistorySource({"clarify": [100, 300]}))
        code, r, _ = self.run_gate(reg, "--module", "clarify", "--calls", "2")
        self.assertEqual((code, r["allowed"], r["samples"], r["expected_tokens"], r["basis"]),
                         (0, True, 2, 800, "historical_input_output_estimate"))

    def test_measured_ledger_events_are_the_fallback_when_the_history_has_nothing(self):
        reg = self.registry()
        reg.add_usage_source(HistorySource())
        self.seed_measured(300)
        led.write_ledger(self.ctx(), make_event("e1", at("2026-11-30T09:10:00" + TZ), tokens=999, execution_hours=0.1,
                                                source="t", basis="average_x2_estimate"))     # an estimate is not a sample
        code, r, _ = self.run_gate(reg, "--module", "clarify")
        self.assertEqual((code, r["samples"], r["expected_tokens"], r["basis"]), (0, 1, 600, "ledger_measured_samples"))

    def test_no_sample_anywhere_blocks_when_a_history_exists_but_is_empty(self):
        reg = self.registry()
        reg.add_usage_source(HistorySource())
        code, r, _ = self.run_gate(reg, "--module", "clarify")
        self.assertEqual((code, r["allowed"], r["reason"]), (1, False, "no_samples"))

    def test_a_machine_without_any_call_history_estimates_zero_and_a_null_token_limit_never_blocks(self):
        code, r, _ = self.run_gate(self.registry(), "--module", "clarify")
        self.assertEqual((code, r["allowed"], r["expected_tokens"], r["basis"]), (0, True, 0, "no_call_history"))
        self.settings["limits"] = {"tokens_m": None, "execution_hours": None}
        code, r, _ = self.run_gate(self.registry(), "--module", "clarify")
        self.assertEqual((code, r["allowed"], r["remaining_tokens"]), (0, True, None))

    def test_a_failing_history_never_blocks_by_itself_it_warns_and_falls_back(self):
        reg = self.registry()
        reg.add_usage_source(HistorySource(fail=True))
        self.seed_measured(200)
        code, r, err = self.run_gate(reg, "--module", "clarify")
        self.assertEqual((code, r["basis"]), (0, "ledger_measured_samples"))
        self.assertTrue(any("history folder unreadable" in w for w in r["warnings"]))
        self.assertIn("warning:", err)

    def test_the_decision_log_keeps_the_basis(self):
        reg = self.registry()
        self.run_gate(reg, "--module", "clarify")
        line = json.loads(gate.decisions_path(self.ctx()).read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(line["basis"], "no_call_history")

    def test_record_reported_tokens_and_repeat_is_idempotent(self):
        reg = self.registry()
        reg.add_usage_source(HistorySource({"clarify": [100]}))
        code, r, _ = self.run_gate(reg, "--module", "clarify", "--record", "--id", "call-1", "--hours", "0.5", "--tokens", "1234")
        self.assertEqual(code, 0)
        self.assertEqual((r["recorded"]["tokens"], r["recorded"]["basis"], r["recorded"]["source"], r["used_tokens"]),
                         (1234, "reported_usage", "release_ops.gate:clarify", 1234))
        code, r, _ = self.run_gate(reg, "--module", "clarify", "--record", "--id", "call-1", "--hours", "0.5", "--tokens", "1234",
                                   now="2026-11-30T11:00:00" + TZ)
        self.assertEqual((code, r["used_tokens"]), (0, 1234))            # not counted twice; the first time is kept
        ledger = led.read_ledger(led.ledger_path(self.ctx()))
        self.assertEqual([e["at"] for e in ledger["events"]], ["2026-11-30T10:00:00" + TZ])

    def test_record_without_tokens_uses_the_estimate(self):
        reg = self.registry()
        reg.add_usage_source(HistorySource({"clarify": [100, 300]}))
        code, r, _ = self.run_gate(reg, "--module", "clarify", "--record", "--id", "call-2", "--hours", "0.25")
        self.assertEqual((code, r["recorded"]["tokens"], r["recorded"]["basis"]), (0, 400, "average_x2_estimate"))

    def test_record_needs_id_hours_and_a_token_amount_when_there_is_no_sample(self):
        reg = self.registry()
        reg.add_usage_source(HistorySource())
        for argv in (("--record",), ("--record", "--id", "x"), ("--record", "--hours", "1")):
            code, r, err = self.run_gate(reg, "--module", "clarify", *argv)
            self.assertEqual((code, r), (2, None))
        code, r, err = self.run_gate(reg, "--module", "clarify", "--record", "--id", "x", "--hours", "1")
        self.assertEqual((code, r), (2, None))
        self.assertIn("--tokens is required", err)

    def test_record_is_not_blocked_by_the_limits_the_call_already_happened(self):
        self.settings["limits"] = {"tokens_m": 0.001, "execution_hours": 1}
        code, r, _ = self.run_gate(self.registry(), "--sample", "5000", "--record", "--id", "late", "--hours", "1", "--tokens", "9000")
        self.assertEqual((code, r["allowed"], r["used_tokens"]), (0, False, 9000))

    def test_sample_option_still_works_and_one_of_sample_or_module_is_required(self):
        code, r, _ = self.run_gate(self.registry(), "--sample", "100", "--sample", "300")
        self.assertEqual((code, r["expected_tokens"]), (0, 400))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            cli.build_parser(self.registry()).parse_args(["ledger", "gate"])


if __name__ == "__main__":
    unittest.main()
