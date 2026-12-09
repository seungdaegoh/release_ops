"""`plan view add|list`: a second reviewer's view of an item is kept as it is, apart from the plan items."""
import json
import subprocess
import sys
from pathlib import Path

from release_ops.core.context import Context
from release_ops.plan.views import ViewStore
from tests.helpers import TZ, TempRoot

SRC = Path(__file__).resolve().parents[1] / "src"


class PlanViewsTest(TempRoot):
    def cli(self, *args, now="2026-11-30T09:00:00"):
        self.write_settings()
        return subprocess.run([sys.executable, "-m", "release_ops.cli", "--root", str(self.root), "--now", now + TZ, *args],
                              cwd=self.cwd, env={"PYTHONPATH": str(SRC), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True)

    def add(self, *extra, now="2026-11-30T09:00:00"):
        base = ["plan", "view", "add", "--item", "T-1", "--source", "SKILL_forge", "--skill", "think-tasks", "--summary", "needs a Gate 2 check"]
        return self.cli(*base, *extra, now=now)

    def test_a_view_is_stored_listed_and_survives_a_new_process(self):
        added = self.add("--differs")
        self.assertEqual(added.returncode, 0, added.stderr)
        view = json.loads(added.stdout)["view"]
        self.assertEqual((view["item_id"], view["source"], view["skill"], view["differs_from_core"]), ("T-1", "SKILL_forge", "think-tasks", True))
        self.assertEqual(view["at"], "2026-11-30T09:00:00+09:00")
        self.add(now="2026-11-30T10:00:00")
        listed = json.loads(self.cli("plan", "view", "list").stdout)["views"]
        self.assertEqual([v["differs_from_core"] for v in listed], [True, False])
        self.assertEqual(len({v["view_id"] for v in listed}), 2)
        only = json.loads(self.cli("plan", "view", "list", "--item", "T-2").stdout)["views"]
        self.assertEqual(only, [])

    def test_the_summary_is_kept_exactly_and_never_interpreted(self):
        text = "  Gate 2: 승인 필요 — {\"not\": \"parsed\"}  "
        self.cli("plan", "view", "add", "--item", "T-1", "--source", "x", "--skill", "s", "--summary", text)
        self.assertEqual(json.loads(self.cli("plan", "view", "list").stdout)["views"][0]["summary"], text)

    def test_missing_fields_are_refused(self):
        result = self.cli("plan", "view", "add", "--item", "T-1", "--source", "x", "--skill", "s", "--summary", "")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(self.cli("plan", "view", "list").stdout)["views"], [])

    def test_when_an_extension_owns_the_plan_only_views_are_written(self):
        self.settings["plan"] = {"owner": "SKILL_forge", "source": "todo.md"}
        (self.root / "todo.md").write_text("# their todo\n", encoding="utf-8")
        refused = self.cli("plan", "upsert", "--item", json.dumps({"id": "T-1", "title": "a", "status": "ready", "acceptance": ["x"]}))
        self.assertEqual(refused.returncode, 1)
        self.assertEqual(self.add("--differs").returncode, 0)
        self.assertEqual((self.root / "todo.md").read_text(encoding="utf-8"), "# their todo\n")
        self.assertFalse(list(self.root.rglob("items.json")))
        self.assertEqual(len(json.loads(self.cli("plan", "view", "list").stdout)["views"]), 1)

    def test_the_store_restores_what_was_written(self):
        ctx = Context.create(self.root, environ={"RELEASE_OPS_STATE_DIR": str(self.root / "state")})
        ViewStore(ctx).add({"item_id": "T-9", "source": "a", "skill": "b", "summary": "c", "differs_from_core": False}, ctx.now)
        again = ViewStore(Context.create(self.root, environ={"RELEASE_OPS_STATE_DIR": str(self.root / "state")}))
        self.assertEqual(again.list()[0]["item_id"], "T-9")
        self.assertEqual(again.list("T-9")[0]["view_id"], "V-0001")
