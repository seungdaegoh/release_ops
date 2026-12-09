"""`release-ops status`: one read-only view of what Core and the attached extensions know.

Nothing here writes a file or collects usage. A section of an extension that fails is named with its error and the rest is still
shown. Collection state is what the last `ledger sync` reported; a source never synced is shown as not collected, which is
different from measured zero usage.
"""
import json
from datetime import datetime

from release_ops.ext.stacks import StackStore
from release_ops.ledger import ai_time, ledger as led, user_time
from release_ops.plan import PlanStore
from release_ops.plan.views import ViewStore
from release_ops.plan.owner import plan_owner
from release_ops.supervisor.steps import open_items_warning
from release_ops.work import record


def collection_path(ctx):
    return ctx.state_dir / "autonomy" / "last-collection.json"


def save_collection(ctx, report):
    """Called by `ledger sync`: keep what each source reported, so `status` can show it without collecting again."""
    path = collection_path(ctx)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"at": ctx.now.isoformat(), "report": report}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass        # a status aid must never break collection


def _collection(ctx, registry):
    try:
        saved = json.loads(collection_path(ctx).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    reported = {item.get("source"): item for item in saved.get("report", [])}
    sources = []
    for source in registry.usage_sources:
        name = getattr(source, "name", type(source).__name__)
        item = reported.get(name)
        sources.append({"source": name, "collected": False} if item is None else
                       {"source": name, "ok": item["ok"], "error": item.get("error"), "last_success": item.get("last_success"),
                        "recorded": item.get("recorded", 0)})
    return {"last_sync": saved.get("at"), "sources": sources}


def _person_time(ctx):
    settings = user_time.deep_settings(ctx)
    day, week = user_time.usage(user_time.Store(ctx, settings).events(), ctx, ctx.now)
    return {"used_minutes": {"day": round(day, 1), "week": round(week, 1)},
            "limits": {"daily_minutes": settings.get("daily_minutes"), "weekly_minutes": settings.get("weekly_minutes")}}


def _work(ctx, registry, recent=5):
    states = record.Store(ctx, registry).all_states()
    brief = lambda s: {"work_id": s["work_id"], "entrypoint": s["entrypoint"], "status": s["status"], "task_ids": s["task_ids"],
                       "last_event_at": s["last_event_at"]}
    finished = sorted((s for s in states if s["status"] not in record.OPEN_STATUSES), key=lambda s: s.get("finished_at") or s["last_event_at"], reverse=True)
    return {"open": [brief(s) for s in states if s["status"] in record.OPEN_STATUSES], "recent": [brief(s) for s in finished[:recent]]}


def _plan(ctx):
    owner = plan_owner(ctx.config)
    views = len(ViewStore(ctx).list())
    if owner:
        return {"owner": owner, "source": str(ctx.root / ((ctx.config.get("plan") or {}).get("source") or "")), "views": views}
    items = PlanStore(ctx).list()
    by_status = {}
    for item in items:
        by_status[item["status"]] = by_status.get(item["status"], 0) + 1
    edited = sorted(str(p) for p in (ctx.state_dir / "plan").glob("todo.edited*.md"))
    out = {"owner": "core", "items": len(items), "by_status": by_status, "open_questions": sum(len(i.get("open_questions") or []) for i in items), "views": views}
    if edited:
        out["edited_views"] = edited
    return out


def build(ctx, registry):
    warnings = []
    ledger = led.transition(led.read_ledger(led.ledger_path(ctx)), ctx.config.data, ctx.now)    # rolled in memory only
    sections = {}
    for section in registry.status_sections:
        name = getattr(section, "name", type(section).__name__)
        try:
            sections[name] = {"lines": [str(line) for line in section.render(ctx)]}
        except Exception as exc:  # noqa: BLE001  one extension section must not hide the rest
            sections[name] = {"error": "%s: %s" % (type(exc).__name__, exc)}
            warnings.append("status section %s failed: %s: %s" % (name, type(exc).__name__, exc))
    ai = ai_time.compute(ctx, registry, ledger)
    return {
        "now": ctx.now.isoformat(),
        "ledger": {"week_start": ledger["week_start"], "next_reset": ledger["next_reset"], "actual": ledger["actual"], "limits": ledger["limits"]},
        "ai_time": {name: {k: ai[name][k] for k in ("start", "a", "b", "parallel", "events", "estimated")} for name in ("week", "day")},
        "person_time": _person_time(ctx),
        "work": _work(ctx, registry),
        "open_items": open_items_warning(ctx, registry),
        "plan": _plan(ctx),
        "stacks": [{"name": s["name"], "status": s["status"], "enabled": s["enabled"], "skills": len(s["skills"])} for s in StackStore(ctx).list()],
        "collection": _collection(ctx, registry),
        "sections": sections,
        "knowledge": list(registry.knowledge_dirs),
        "warnings": warnings,
    }
