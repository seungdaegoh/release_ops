"""`release-ops status`: one read-only view of plan, work, time, budget and extension sections."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from tests.helpers import TZ, TempRoot

SRC = Path(__file__).resolve().parents[1] / "src"


class StatusCommandTest(TempRoot):
    def run_cli(self, *args, now="2026-11-30T09:00:00", plugin_dir=None):
        self.write_settings()
        path = str(SRC) + (":" + str(plugin_dir) if plugin_dir else "")
        return subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), "--now", now + TZ, *args],
                              cwd=self.cwd, env={"PYTHONPATH": path, "PATH": "/usr/bin:/bin"}, capture_output=True, text=True)

    def status(self, **kw):
        result = self.run_cli("status", **kw)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def plugin(self, body):
        pkg = self.root / "plug"
        pkg.mkdir(exist_ok=True)
        (pkg / "status_ext.py").write_text(body, encoding="utf-8")
        self.settings["extensions"] = ["status_ext"]
        return pkg

    def snapshot(self):
        return {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(self.root.rglob("*")) if p.is_file()}

    def test_with_no_extension_everything_core_knows_is_shown(self):
        shown = self.status()
        for key in ("ledger", "ai_time", "person_time", "work", "plan", "stacks", "collection", "sections", "knowledge", "warnings"):
            self.assertIn(key, shown)
        self.assertEqual(shown["plan"]["owner"], "core")
        self.assertEqual(shown["work"]["open"], [])
        self.assertEqual(shown["person_time"]["limits"]["daily_minutes"], 90)
        self.assertEqual(shown["sections"], {})

    def test_open_and_recent_work_and_plan_counts_appear(self):
        self.run_cli("step", "begin", "talk")
        self.run_cli("plan", "upsert", "--item", json.dumps({"id": "T-1", "title": "a", "status": "ready", "acceptance": ["x"]}))
        self.run_cli("plan", "upsert", "--item", json.dumps({"id": "T-2", "title": "b", "status": "planned", "open_questions": ["q"]}))
        shown = self.status(now="2026-11-30T09:20:00")
        self.assertEqual(len(shown["work"]["open"]), 1)
        self.assertEqual(shown["work"]["open"][0]["entrypoint"], "talk")
        self.assertEqual(shown["plan"]["by_status"], {"ready": 1, "planned": 1})
        self.assertEqual(shown["plan"]["open_questions"], 1)
        self.run_cli("step", "end", "talk", now="2026-11-30T09:25:00")
        done = self.status(now="2026-11-30T09:26:00")
        self.assertEqual(done["work"]["open"], [])
        self.assertEqual(done["work"]["recent"][0]["status"], "completed")

    def test_status_sections_and_knowledge_folders_of_an_extension_are_shown_by_name(self):
        pkg = self.plugin("class S:\n    name = 'release'\n    def render(self, ctx):\n        return ['v1.2 ready', 'tag pending']\n"
                          "def register(r):\n    r.add_status_section(S())\n    r.add_knowledge('/opt/knowledge/a')\n")
        shown = self.status(plugin_dir=pkg)
        self.assertEqual(shown["sections"], {"release": {"lines": ["v1.2 ready", "tag pending"]}})
        self.assertEqual(shown["knowledge"], ["/opt/knowledge/a"])

    def test_a_failing_section_is_named_with_a_warning_and_the_rest_is_still_shown(self):
        pkg = self.plugin("class Bad:\n    name = 'broken'\n    def render(self, ctx):\n        raise RuntimeError('boom')\n"
                          "class Good:\n    name = 'fine'\n    def render(self, ctx):\n        return ['ok']\n"
                          "def register(r):\n    r.add_status_section(Bad())\n    r.add_status_section(Good())\n")
        result = self.run_cli("status", plugin_dir=pkg)
        self.assertEqual(result.returncode, 0)
        shown = json.loads(result.stdout)
        self.assertEqual(shown["sections"]["fine"], {"lines": ["ok"]})
        self.assertIn("boom", shown["sections"]["broken"]["error"])
        self.assertTrue(any("broken" in w for w in shown["warnings"]))
        self.assertIn("broken", result.stderr)
        self.assertEqual(shown["plan"]["owner"], "core")

    def test_status_changes_no_file(self):
        self.run_cli("step", "begin", "talk")
        self.run_cli("plan", "upsert", "--item", json.dumps({"id": "T-1", "title": "a", "status": "ready", "acceptance": ["x"]}))
        self.run_cli("ledger", "sync")
        before = self.snapshot()
        self.status(now="2026-11-30T09:30:00")
        self.status(now="2026-12-08T09:30:00")        # even across a budget-week reset the ledger file is not rewritten
        self.assertEqual(self.snapshot(), before)

    def test_the_last_collection_report_of_ledger_sync_is_shown_as_a_collection_state(self):
        pkg = self.plugin("from release_ops.ext.api import CollectResult\n"
                          "class Src:\n    name = 'product'\n    def collect(self, ctx, since, until):\n        return CollectResult(events=[], ok=False, error='offline', last_success=None, covered=(since, until))\n"
                          "def register(r):\n    r.add_usage_source(Src())\n")
        self.assertEqual(self.status(plugin_dir=pkg)["collection"]["sources"], [{"source": "product", "collected": False}])
        self.run_cli("ledger", "sync", plugin_dir=pkg)
        shown = self.status(plugin_dir=pkg)["collection"]
        self.assertEqual(shown["sources"][0]["source"], "product")
        self.assertFalse(shown["sources"][0]["ok"])
        self.assertEqual(shown["sources"][0]["error"], "offline")
