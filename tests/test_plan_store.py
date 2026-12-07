from datetime import datetime, timezone

import pytest

from release_ops.core.context import Context
from release_ops.plan.store import PlanStore


def make_store(tmp_path):
    ctx = Context.create(tmp_path, environ={"RELEASE_OPS_STATE_DIR": str(tmp_path / "state")})
    return PlanStore(ctx)


def test_plan_store_creates_and_preserves_revisions(tmp_path):
    store = make_store(tmp_path)
    at = datetime(2026, 12, 8, tzinfo=timezone.utc)
    original = {"id": "T-001", "title": "Parse input", "status": "planned", "acceptance": ["parser works"]}
    store.upsert(original, at)
    revised = dict(original, status="ready", acceptance=["parser handles empty input"])
    updated = store.upsert(revised, at)

    assert updated["revision"] == 2
    assert updated["status"] == "ready"
    assert len(updated["history"]) == 1
    assert updated["history"][0]["status"] == "planned"
    assert store.list() == [updated]


def test_plan_store_validates_required_fields_and_status(tmp_path):
    store = make_store(tmp_path)
    at = datetime(2026, 12, 8, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="requires id"):
        store.upsert({"title": "missing id"}, at)
    with pytest.raises(ValueError, match="unsupported plan status"):
        store.upsert({"id": "T-2", "title": "bad", "status": "unknown", "acceptance": ["ok"]}, at)


def test_plan_store_links_work_once(tmp_path):
    store = make_store(tmp_path)
    at = datetime(2026, 12, 8, tzinfo=timezone.utc)
    store.upsert({"id": "T-003", "title": "Test", "status": "ready", "acceptance": ["passes"]}, at)
    store.link_work("T-003", "W-1", at)
    item = store.link_work("T-003", "W-1", at)
    assert item["work_ids"] == ["W-1"]
    with pytest.raises(KeyError, match="unknown plan item"):
        store.link_work("missing", "W-2", at)
