"""`step begin|end|check`: the thin commands that keep the order and the accounting of one step in Core code.

The agent still decides what to do inside a step. These commands only apply what a step declares: the person-time rule of its
kind, one work record, and the closing accounting. Core never reads the content of the work.

Exit codes follow `time`: 0 go, 3 time limit reached (save and leave), 4 near the limit (ask the person, run `time ack`, begin
again), 1 refused or incomplete (see the message), 2 usage error / nothing to close.
"""
import contextlib
import io
import json
import sys
from datetime import datetime

from release_ops.ledger import user_time
from release_ops.plan import PlanStore, sync_view
from release_ops.plan.owner import plan_owner
from release_ops.supervisor.service import begin_step, finish_step
from release_ops.work import record


def _store(ctx, registry):
    return record.Store(ctx, registry)


def _declared_kind(ctx, registry, step):
    """attended / autonomous from a cycle or from the `user_time` settings; None when nothing declares the step."""
    settings = user_time.deep_settings(ctx)
    if step in settings["attended"] or any(s.name == step and s.kind == "attended" for c in registry.cycles for s in c.steps):
        return "attended"
    if step in settings["autonomous"] or any(s.name == step and s.kind == "autonomous" for c in registry.cycles for s in c.steps):
        return "autonomous"
    return None


def _say(result):
    for line in result.err:
        print(line, file=sys.stderr)
    return list(result.out)


def begin(ctx, registry, step, tasks=(), title=None, mode=None):
    """Declared? -> the time rule of its kind -> a work record (an open twin is reused). Prints one JSON object."""
    kind = _declared_kind(ctx, registry, step)
    if kind is None:
        print("release-ops: step %r is not declared by a cycle or by the user_time settings" % step, file=sys.stderr)
        return 1
    timed = user_time.run(ctx, registry, "start" if kind == "attended" else "call", step, mode)
    messages = _say(timed)
    out = {"step": step, "kind": kind, "started": False, "work_id": None, "reused": False, "messages": messages}
    if timed.code != 0:       # 3: limit reached, 4: near the limit. No work is started; the messages say what to do.
        out["exit"] = timed.code
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return timed.code
    store = _store(ctx, registry)
    with record.start_lock(store):
        work_id, reused = record.start_work(store, step, list(tasks or []), ctx.now, title=title or "")
    out.update(started=True, work_id=work_id, reused=bool(reused))
    if work_id:
        _link_plan_items(ctx, work_id, tasks)
    if work_id is None:
        out["messages"].append("work not recorded: the entrypoint %r is excluded by policy" % step)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _link_plan_items(ctx, work_id, tasks):
    """Add the work to each named plan item (once). A plan owned by a stack is not written; an unknown id only gets a note."""
    if not tasks or plan_owner(ctx.config):
        return
    store = PlanStore(ctx)
    linked = False
    for task in tasks:
        try:
            store.link_work(task, work_id, ctx.now)
            linked = True
        except KeyError:
            print("note: plan item %s does not exist; the work %s is recorded without a plan link" % (task, work_id), file=sys.stderr)
    if linked:
        sync_view(ctx, store.list())          # the generated view lists "Work:" per item


def _unaccounted(store, step):
    return [s for s in store.all_states()
            if s["entrypoint"] == step and s["status"] in record.OUTCOMES and not s["parent_work_id"]
            and not record._is_accounted(store, s["work_id"])]


def end(ctx, registry, step, outcome="completed", reports=(), note=None, work_id=None):
    """Finish and account the work of this step, then stop (attended) or seal (autonomous) its time. Prints one JSON object.

    If accounting fails the time is still closed and the exit code is 1; running `step end` again repeats only the accounting."""
    kind = _declared_kind(ctx, registry, step)
    if kind is None:
        print("release-ops: step %r is not declared by a cycle or by the user_time settings" % step, file=sys.stderr)
        return 1
    store = _store(ctx, registry)
    if work_id:
        try:
            state = store.load(work_id)
        except record.RecordError as exc:
            print("release-ops: %s" % exc, file=sys.stderr)
            return 2
        targets = [state]
    else:
        targets = [s for s in store.all_states() if s["entrypoint"] == step and s["status"] in record.OPEN_STATUSES]
    if len(targets) > 1:
        print("release-ops: %d open works for step %r (%s); pass --work-id" % (len(targets), step, ", ".join(s["work_id"] for s in targets)),
              file=sys.stderr)
        return 2
    out = {"step": step, "kind": kind, "work_id": None, "accounted": None, "messages": []}
    code, retried = 0, False
    at = ctx.now
    if targets and targets[0]["status"] in record.OPEN_STATUSES:
        out["work_id"] = targets[0]["work_id"]
        buffer = io.StringIO()
        ns = record.argparse_ns(work_id=out["work_id"], outcome=outcome, report=list(reports or []), note=note)
        with contextlib.redirect_stdout(buffer):
            code = record.cmd_finish(store, ns, at)
        out["messages"] += buffer.getvalue().splitlines()
        out["accounted"] = code == 0
    else:
        pending = [targets[0]] if targets else _unaccounted(store, step)
        retried = bool(pending)
        for state in pending:       # a retry: the work is already finished, only its accounting is left
            out["work_id"] = state["work_id"]
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = max(code, record.account_safely(store, state["work_id"], at))
            out["messages"] += buffer.getvalue().splitlines()
            out["accounted"] = code == 0
    closed = finish_step(ctx, registry, step)
    out["messages"] += _say(closed)
    out["time"] = "stopped" if kind == "attended" and closed.code == 0 else ("sealed" if closed.code == 0 else "not closed")
    if closed.code == 2 and retried and kind == "attended":
        out["time"] = "no open session"   # the first call already stopped it; a retry only repeats the accounting
        closed.code = 0
    if code:
        out["messages"].append("accounting incomplete: run `release-ops step end %s` again to repeat it" % step)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return code or closed.code


def check(ctx, registry):
    """List what is still open: timed sessions and works. Read-only. Exit 1 when something is open, so a missed end shows."""
    settings = user_time.deep_settings(ctx)
    sessions = []
    for name, session in user_time.Store(ctx, settings).sessions():
        started = datetime.fromisoformat(session["started"])
        sessions.append({"step": name, "started": session["started"], "minutes_open": round((ctx.now - started).total_seconds() / 60, 1)})
    works = [{"work_id": s["work_id"], "entrypoint": s["entrypoint"], "status": s["status"], "last_event_at": s["last_event_at"]}
             for s in _store(ctx, registry).all_states() if s["status"] in record.OPEN_STATUSES]
    out = {"open_sessions": sessions, "open_works": works}
    print(json.dumps(out, ensure_ascii=False, indent=2))
    for item in sessions:
        print("warning: time session for step %s is still open (%.1f min); close it with `step end %s`" % (item["step"], item["minutes_open"], item["step"]), file=sys.stderr)
    for item in works:
        print("warning: work %s (%s, %s) is still open" % (item["work_id"], item["entrypoint"], item["status"]), file=sys.stderr)
    return 1 if sessions or works else 0


def open_items_warning(ctx, registry):
    """One-line-per-item text used at the end of `checkup` and `ledger sync` (same facts as `step check`)."""
    settings = user_time.deep_settings(ctx)
    lines = []
    for name, session in user_time.Store(ctx, settings).sessions():
        lines.append("open time session: step %s since %s (close with `step end %s`)" % (name, session["started"], name))
    for s in _store(ctx, registry).all_states():
        if s["status"] in record.OPEN_STATUSES:
            lines.append("open work: %s (%s, %s)" % (s["work_id"], s["entrypoint"], s["status"]))
    return lines
