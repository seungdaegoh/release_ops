from datetime import datetime, timezone
from pathlib import Path

from release_ops.core.context import Context
from release_ops.plan.view import sync_view


def ctx(tmp_path):
    root = tmp_path / "project"
    root.mkdir(exist_ok=True)
    return Context.create(root, environ={"RELEASE_OPS_STATE_DIR": str(tmp_path / "state")},
                          now=datetime(2026, 12, 8, tzinfo=timezone.utc))


def test_sync_view_writes_owned_plan_view(tmp_path):
    c = ctx(tmp_path)
    result = sync_view(c, [{"id": "T-1", "title": "Implement", "status": "ready", "acceptance": ["tests pass"]}])
    view = (c.root / "todo.md").read_text(encoding="utf-8")
    assert result["written"] is True
    assert "T-1 — Implement" in view
    assert "<!-- release-ops: generated plan view" in view


def test_sync_view_preserves_unowned_todo(tmp_path):
    c = ctx(tmp_path)
    path = c.root / "todo.md"
    path.write_text("user content\n", encoding="utf-8")
    result = sync_view(c, [], path)
    assert result["conflict"] is True
    assert path.read_text(encoding="utf-8") == "user content\n"


def test_sync_view_backs_up_edits_before_regenerating(tmp_path):
    c = ctx(tmp_path)
    path = c.root / "todo.md"
    sync_view(c, [], path)
    path.write_text(path.read_text(encoding="utf-8") + "manual edit\n", encoding="utf-8")
    result = sync_view(c, [{"id": "T-2", "title": "New", "status": "planned", "acceptance": []}], path)
    assert result["backup"]
    assert Path(result["backup"]).read_text(encoding="utf-8").endswith("manual edit\n")
    assert "T-2 — New" in path.read_text(encoding="utf-8")
