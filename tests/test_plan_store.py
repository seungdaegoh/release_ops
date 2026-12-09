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


def test_a_planned_item_may_have_open_questions_instead_of_acceptance(tmp_path):
    store = make_store(tmp_path)
    at = datetime(2026, 12, 8, tzinfo=timezone.utc)
    saved = store.upsert({"id": "T-9", "title": "Not yet clear", "status": "planned", "open_questions": ["Which report format?"]}, at)
    assert saved["open_questions"] == ["Which report format?"]
    blocked = store.upsert({"id": "T-10", "title": "Waiting", "status": "blocked", "open_questions": ["Who approves?"]}, at)
    assert blocked["status"] == "blocked"


@pytest.mark.parametrize("status", ["ready", "in_progress", "completed"])
def test_a_started_or_finished_item_needs_acceptance(tmp_path, status):
    store = make_store(tmp_path)
    at = datetime(2026, 12, 8, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="acceptance"):
        store.upsert({"id": "T-11", "title": "No criteria", "status": status, "open_questions": ["still unknown"]}, at)


def test_a_planned_item_with_neither_acceptance_nor_questions_is_refused(tmp_path):
    store = make_store(tmp_path)
    at = datetime(2026, 12, 8, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="acceptance or open_questions"):
        store.upsert({"id": "T-12", "title": "Empty", "status": "planned"}, at)


def test_open_questions_must_be_a_list_of_text(tmp_path):
    store = make_store(tmp_path)
    at = datetime(2026, 12, 8, tzinfo=timezone.utc)
    with pytest.raises(ValueError, match="open_questions"):
        store.upsert({"id": "T-13", "title": "Bad", "status": "planned", "open_questions": "one string"}, at)
    with pytest.raises(ValueError, match="open_questions"):
        store.upsert({"id": "T-13", "title": "Bad", "status": "planned", "open_questions": [1]}, at)


def test_a_cancelled_item_needs_neither(tmp_path):
    store = make_store(tmp_path)
    at = datetime(2026, 12, 8, tzinfo=timezone.utc)
    assert store.upsert({"id": "T-14", "title": "Dropped", "status": "cancelled"}, at)["status"] == "cancelled"


def test_upsert_keeps_the_work_links_when_the_caller_does_not_pass_them(tmp_path):
    """Found by core_checks (plan_and_run_one): saving a status change dropped work_ids, so the item lost its link to the work."""
    store = make_store(tmp_path)
    at = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)
    store.upsert({"id": "T-5", "title": "t", "status": "ready", "acceptance": ["a"]}, at)
    store.link_work("T-5", "W-1", at)
    item = store.upsert({"id": "T-5", "title": "t", "status": "completed", "acceptance": ["a"]}, at)
    assert item["work_ids"] == ["W-1"]
    explicit = store.upsert({"id": "T-5", "title": "t", "status": "completed", "acceptance": ["a"], "work_ids": ["W-1", "W-2"]}, at)
    assert explicit["work_ids"] == ["W-1", "W-2"]      # what the caller passes is kept as given
