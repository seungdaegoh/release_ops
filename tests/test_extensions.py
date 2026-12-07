import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from release_ops.core.config import ConfigError, load_config
from release_ops.ext.api import CollectResult
from release_ops.ext.loader import load_extensions
from release_ops.ledger import usage
from release_ops.ledger.events import make_event
from tests.helpers import TZ, TempRoot, at


class FakeSource:
    def __init__(self, name, events=(), fail=None):
        self.name, self.events, self.fail = name, list(events), fail

    def collect(self, ctx, since, until):
        if self.fail == "raise":
            raise RuntimeError("transcript folder unreadable")
        if self.fail == "soft":
            return CollectResult(ok=False, error="partial")
        return CollectResult(events=self.events, last_success=ctx.now)


def ev(i, tokens, hours=0.0, when="2026-11-29T09:00:00" + TZ):
    return make_event(i, at(when), tokens=tokens, execution_hours=hours, source="fake")


class ExtensionTest(TempRoot):
    def test_core_alone_needs_no_extension(self):
        registry = load_extensions(load_config(self.root, cwd=self.cwd, environ={}))
        self.assertEqual((registry.loaded, registry.warnings), ([], []))
        ledger, report = usage.sync(self.ctx(), registry)
        self.assertEqual((report, ledger["actual"]["tokens"]), ([], 0))

    def test_module_extension_loads_and_failures_are_reported_not_fatal(self):
        pkg = self.root / "plug"
        pkg.mkdir()
        (pkg / "good_ext.py").write_text("def register(r):\n    r.add_status_section('x')\n", encoding="utf-8")
        (pkg / "bad_ext.py").write_text("raise ImportError('missing dependency')\n", encoding="utf-8")
        (pkg / "old_ext.py").write_text("API_VERSION = 99\ndef register(r): pass\n", encoding="utf-8")
        sys.path.insert(0, str(pkg))
        self.addCleanup(sys.path.remove, str(pkg))
        reg = load_extensions(type("C", (), {"get": lambda s, k, d=None: ["good_ext", "bad_ext", "old_ext", "nope_ext"]})())
        self.assertEqual([(n, s) for n, s, _ in reg.loaded], [("good_ext", "ok"), ("bad_ext", "failed"), ("old_ext", "failed"), ("nope_ext", "failed")])
        self.assertEqual(reg.status_sections, ["x"])

    def test_a_bad_extensions_setting_stops(self):
        for bad in ("x", [1], [""]):
            with self.assertRaises(ConfigError):
                load_extensions(type("C", (), {"get": lambda s, k, d=None, b=bad: b})())

    def test_failing_source_does_not_stop_the_others_and_is_not_zero_usage(self):
        reg = self.registry()
        for s in (FakeSource("a", fail="raise"), FakeSource("b", fail="soft"), FakeSource("c", [ev("c1", 5)])):
            reg.add_usage_source(s)
        ledger, report = usage.sync(self.ctx(), reg)
        self.assertEqual([(r["source"], r["ok"]) for r in report], [("a", False), ("b", False), ("c", True)])
        self.assertIn("unreadable", report[0]["error"])
        self.assertEqual(ledger["actual"]["tokens"], 5)

    def test_cli_runs_with_zero_extensions(self):
        env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PATH": "/usr/bin:/bin"}
        out = subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), "ext", "list"], cwd=self.cwd,
                             env=env, capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (0, ""))


class ConfigBlockTest(TempRoot):
    def test_block_keeps_known_keys_and_doctor_names_unknown_ones(self):
        reg = self.registry()
        reg.add_config_block("handoff", {"auto_run_minutes": 20})
        with self.assertRaises(ValueError):
            reg.add_config_block("handoff", {})
        self.settings["handoff"] = {"auto_run_minute": 5, "auto_run_minutes": 30}
        self.settings["user_time"] = {"enabled": True}
        cfg = self.ctx().config
        self.assertEqual(reg.block(cfg, "handoff"), {"auto_run_minutes": 30})
        self.assertEqual(len(reg.unknown_config_keys(cfg)), 2)


if __name__ == "__main__":
    unittest.main()


class EntryPointTest(TempRoot):
    def test_entry_point_plugins_load_only_when_enabled(self):
        from unittest import mock
        calls = []

        class EP:
            name = "fake"

            def load(self):
                return lambda registry: calls.append("registered")

        class Bad:
            name = "bad"

            def load(self):
                raise ImportError("gone")
        with mock.patch("release_ops.ext.loader._entry_points", return_value=[EP(), Bad()]):
            off = load_extensions(load_config(self.root, cwd=self.cwd, environ={}))
            self.assertEqual((calls, off.loaded), ([], []))
            self.settings["entry_points"] = True
            self.write_settings()
            on = load_extensions(load_config(self.root, cwd=self.cwd, environ={}))
        self.assertEqual(calls, ["registered"])
        self.assertEqual([(n, s) for n, s, _ in on.loaded], [("fake", "ok"), ("bad", "failed")])

    def test_doctor_shows_settings_sources_and_plugin_problems(self):
        self.settings["extensions"] = ["nope_ext"]
        self.write_settings()
        env = {"PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PATH": "/usr/bin:/bin"}
        out = subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), "doctor"], cwd=self.cwd, env=env, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("legacy settings", out.stdout)
        self.assertIn("nope_ext", out.stdout)
        self.assertIn("warning:", out.stdout)
