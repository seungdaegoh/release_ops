"""Start / checkpoint / pause / resume / finish record for one unit of work (standard library only).

A task id says WHAT is to be done; a work_id says WHICH EXECUTION of it this is. One task id may have several work_ids;
pause/resume keeps the same work_id; a work with no task has an empty task list.

Files per work: <state>/work/<work_id>/events.jsonl (append-only, the source of truth) and state.json (a cache that
can always be rebuilt from the events). The file formats are unchanged from the original tool.

Rules the tool keeps:
- start is idempotent for an OPEN work with the same entrypoint and task ids (a nested call gets the same work_id back);
  --new forces a separate work. A finished work is never reopened: a later request is a new work_id.
- pause/resume/finish repeated on the same state are no-ops (no duplicate event). finish on a finished work is a no-op.
- elapsed counts running segments only (pause time is excluded); `summary` adds only works without a parent.
- recover never kills anything: it lists open works whose last event is older than --stale-hours and, with --apply,
  marks them `interrupted` (finished_at unknown; the discovery time is recorded separately).
- finish adds the AI time to the budget ledger: the running segments of a work without a parent, less what registered
  deduction providers report, as hours-only events `work:<work_id>:<week>` (tokens unknown), split at the week reset.
  Entrypoints listed in settings `work.wait_entrypoints` also announce their waiting time (each pause->resume gap, at
  most `work.wait_cap_minutes`) through the required hook `work.accounted`. An `accounted` event marks a work as done, so
  a repeated finish or `account --apply` never adds it twice; a failed required hook leaves the work un-accounted so it
  can be repeated, and the ledger ids / hook event ids keep the repeat from double counting.
- Entrypoints in settings `work.excluded_entrypoints` are not recorded unless --force.
- finish --report FILE puts `work_id: <id>` into the report; with settings `work.report_hours_line` (a template with
  `%(hours)s`, e.g. "execution_hours: %(hours)s (measured)") it also puts the measured working time there (a line that starts
  the same way is replaced). The work.finished hook payload carries `elapsed_hours` and `report_paths`.
- `exec ENTRYPOINT [--title T] -- COMMAND ...` runs a command as one new work: the work is started, the command runs with
  RELEASE_OPS_WORK_ID (plus the names in settings `work.exec_env_aliases`) set to its work_id, and the work is finished
  `completed` (exit 0) or `failed`; the command's exit code is returned. If the work cannot be started the command still runs,
  unlinked.
- A failed write exits 1 with a one-line message and no traceback; callers keep working (the record is a log).
"""
import argparse
import contextlib
import io
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from release_ops.core.lock import lock_exclusive, replace_atomic, unlock
from release_ops.ext.registry import Registry
from release_ops.ledger import ledger as ledger_mod
from release_ops.ledger import usage as usage_mod
from release_ops.ledger.events import make_event

SCHEMA_VERSION = 1
OUTCOMES = ("completed", "failed", "abandoned")
OPEN_STATUSES = ("running", "paused")
WORK_ID_RE = re.compile(r"^W-\d{8}-\d{6}-[0-9a-f]{4}$")
REPORT_LINE_RE = re.compile(r"^work_id\s*[:：].*$", re.M)
HOURS_LINE_RE = re.compile(r"^execution_hours\s*[:：].*$", re.M)
NATURAL_ENTRYPOINT = "natural"   # settings work.wait_entrypoints: entrypoints whose pause gaps are the person waiting
WAIT_CAP_DEFAULT = 10  # minutes per pause; settings work.wait_cap_minutes overrides
EXIT_NOT_SAVED = 1
EXIT_BAD = 2


class RecordError(Exception):
    """A user-level problem (unknown id, bad state). Printed as one line, exit 2."""


def iso(moment):
    return moment.isoformat(timespec="seconds")


def check_id(work_id):
    if not WORK_ID_RE.match(work_id or ""):
        raise RecordError("not a work_id: %r" % work_id)
    return work_id


# ---------------------------------------------------------------- events -> state

def fold(events):
    """Rebuild the state from the events (the events are the source of truth)."""
    state = None
    segment = 0
    for event in events:
        kind = event["event_type"]
        at = event["at"]
        if kind == "start":
            segment = 1
            state = {
                "schema_version": SCHEMA_VERSION,
                "work_id": event["work_id"],
                "entrypoint": event["entrypoint"],
                "title": event.get("title", ""),
                "task_ids": list(event.get("task_ids", [])),
                "parent_work_id": event.get("parent_work_id"),
                "status": "running",
                "started_at": at,
                "finished_at": None,
                "finished_at_known": None,
                "outcome": None,
                "last_checkpoint_at": None,
                "last_event_at": at,
                "segments": [{"segment": 1, "start": at, "end": None}],
                "report_paths": [],
                "refs": [],
                "discovered_at": None,
            }
            continue
        if state is None:
            continue
        state["last_event_at"] = at
        if kind == "checkpoint":
            state["last_checkpoint_at"] = at
            for ref in event.get("refs", []):
                if ref not in state["refs"]:
                    state["refs"].append(ref)
        elif kind == "pause" and state["status"] == "running":
            state["status"] = "paused"
            state["segments"][-1]["end"] = at
        elif kind == "resume" and state["status"] == "paused":
            segment += 1
            state["status"] = "running"
            state["segments"].append({"segment": segment, "start": at, "end": None})
        elif kind == "finish" and state["status"] in OPEN_STATUSES:
            if state["segments"][-1]["end"] is None:
                state["segments"][-1]["end"] = at
            state["status"] = event.get("outcome", "completed")
            state["outcome"] = state["status"]
            state["finished_at"] = at
            state["finished_at_known"] = True
            for path in event.get("report_paths", []):
                if path not in state["report_paths"]:
                    state["report_paths"].append(path)
        elif kind == "recovered" and state["status"] in OPEN_STATUSES:
            # the real end is unknown; segment end stays at the last evidence, the discovery time is separate
            if state["segments"][-1]["end"] is None:
                state["segments"][-1]["end"] = event.get("last_evidence_at") or state["last_event_at"]
            state["status"] = "interrupted"
            state["outcome"] = "interrupted"
            state["finished_at"] = None
            state["finished_at_known"] = False
            state["discovered_at"] = at
    if state is not None:
        state["event_count"] = len(events)
    return state


def elapsed_seconds(state, at=None):
    """Seconds spent in running segments. An open segment counts up to `at` (default now)."""
    at = at or datetime.now().astimezone()
    total = 0.0
    for seg in state["segments"]:
        start = datetime.fromisoformat(seg["start"])
        end = datetime.fromisoformat(seg["end"]) if seg["end"] else at
        total += max(0.0, (end - start).total_seconds())
    return total


# ---------------------------------------------------------------- storage

class Store:
    clock = None   # callable -> aware datetime; tests inject it for `exec`

    def __init__(self, ctx, registry=None, id_factory=None):
        self.ctx = ctx
        self.registry = registry or Registry()
        self.id_factory = id_factory or (lambda: secrets.token_hex(2))   # injectable: reproducible ids in tests
        self.base = ctx.state_dir / "work"

    def path(self, work_id):
        return self.base / check_id(work_id)

    def read_events(self, work_id):
        path = self.path(work_id) / "events.jsonl"
        events = []
        if path.is_file():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue  # a torn last line from a crash is ignored; earlier events stay valid
        return events

    def load(self, work_id):
        """State of a work. Rebuilt from events when the cache is missing, damaged or behind them."""
        events = self.read_events(work_id)
        if not events:
            raise RecordError("unknown work_id: %s" % work_id)
        state_file = self.path(work_id) / "state.json"
        try:
            cached = json.loads(state_file.read_text(encoding="utf-8"))
            if cached.get("event_count") == len(events):
                return cached
        except (OSError, ValueError):
            pass
        return fold(events)

    def append(self, work_id, event, guard=None):
        """Append one event under a lock, then refresh the cache. The new state is returned.

        `guard(state)` runs under the same lock on the current state; when it returns False nothing is written and
        None is returned (so two racing pause/finish calls cannot both write). Raises OSError when nothing could be
        written.
        """
        directory = self.path(work_id)
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / ".lock").open("a") as lock:
            lock_exclusive(lock)
            try:
                events = self.read_events(work_id)
                if guard is not None and not guard(fold(events) if events else None):
                    return None
                event = dict(event, work_id=work_id, event_id="e%04d" % (len(events) + 1))
                log = directory / "events.jsonl"
                needs_newline = log.is_file() and log.stat().st_size > 0 and not log.read_bytes().endswith(b"\n")
                with log.open("a", encoding="utf-8") as fh:
                    if needs_newline:
                        fh.write("\n")  # a crash left a torn last line; keep the new event on its own line
                    fh.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
                    fh.flush()
                    os.fsync(fh.fileno())
                state = fold(events + [event])
                self._write_state(directory, state)
                return state
            finally:
                unlock(lock)

    @staticmethod
    def _write_state(directory, state):
        fd, tmp = tempfile.mkstemp(dir=str(directory), prefix=".state-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2, sort_keys=True)
                fh.write("\n")
            replace_atomic(tmp, directory / "state.json")
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            # the events were saved; the cache is rebuilt on the next read
            raise

    def ids(self):
        if not self.base.is_dir():
            return []
        return sorted(p.name for p in self.base.iterdir() if p.is_dir() and WORK_ID_RE.match(p.name))

    def all_states(self):
        out = []
        for work_id in self.ids():
            try:
                out.append(self.load(work_id))
            except RecordError:
                continue
        return out


# ---------------------------------------------------------------- commands

def new_work_id(store, at):
    for _ in range(20):
        candidate = "W-%s-%s" % (at.strftime("%Y%m%d-%H%M%S"), store.id_factory())
        if not store.path(candidate).exists():
            return candidate
    raise OSError("could not allocate a work_id")


def start_work(store, entrypoint, task_ids, at, title="", parent=None, new=False, force=False):
    """Start a work or reuse the open one with the same entrypoint, tasks and parent. Returns (work_id, reused); work_id is
    None when policy excludes the entrypoint. Callers hold the start lock (`cmd_start`, `steps.begin`)."""
    if entrypoint in (store.ctx.config.get("work") or {}).get("excluded_entrypoints", []) and not force:
        return None, False
    task_ids = sorted(set(task_ids or []))
    parent = check_id(parent) if parent else None
    if parent:
        store.load(parent)  # must exist
    if not new:
        for state in store.all_states():
            if (state["status"] in OPEN_STATUSES and state["entrypoint"] == entrypoint
                    and sorted(state["task_ids"]) == task_ids and state["parent_work_id"] == parent):
                return state["work_id"], state["status"]
    work_id = new_work_id(store, at)
    store.append(work_id, {"event_type": "start", "at": iso(at), "entrypoint": entrypoint, "title": title or "",
                           "task_ids": task_ids, "parent_work_id": parent})
    return work_id, False


def _start(store, args, at):
    work_id, reused = start_work(store, args.entrypoint, args.task, at, title=args.title, parent=args.parent, new=args.new, force=args.force)
    if work_id is None:
        print("not recorded: %s is excluded by policy (use --force to record it)" % args.entrypoint)
        return 0
    print(work_id)
    if reused:
        print("reused: an open work with the same entrypoint and tasks already exists (%s)" % reused, file=sys.stderr)
    return 0


@contextlib.contextmanager
def start_lock(store):
    """Serialise the "is there an open twin?" check and the creation, so two racing starts get one work_id."""
    store.base.mkdir(parents=True, exist_ok=True)
    with (store.base / ".start.lock").open("a") as lock:
        lock_exclusive(lock)
        try:
            yield
        finally:
            unlock(lock)


def cmd_start(store, args, at):
    with start_lock(store):
        return _start(store, args, at)


def cmd_checkpoint(store, args, at):
    state = store.load(args.work_id)
    if state["status"] not in OPEN_STATUSES:
        raise RecordError("%s is %s; a finished work is not reopened (start a new work)" % (args.work_id, state["status"]))
    store.append(args.work_id, {"event_type": "checkpoint", "at": iso(at), "note": args.note or "", "refs": list(args.ref or [])})
    print("checkpoint recorded for %s" % args.work_id)
    return 0


def cmd_pause(store, args, at):
    state = store.load(args.work_id)
    if state["status"] == "paused":
        print("no change: %s is already paused" % args.work_id)
        return 0
    if state["status"] != "running":
        raise RecordError("%s is %s; it cannot be paused" % (args.work_id, state["status"]))
    if store.append(args.work_id, {"event_type": "pause", "at": iso(at), "reason": args.reason or ""},
                    guard=lambda st: st["status"] == "running") is None:
        print("no change: %s is no longer running" % args.work_id)
        return 0
    print("paused %s" % args.work_id)
    return 0


def cmd_resume(store, args, at):
    state = store.load(args.work_id)
    if state["status"] == "running":
        print("no change: %s is already running" % args.work_id)
        return 0
    if state["status"] != "paused":
        raise RecordError("%s is %s; a finished work is not resumed (start a new work)" % (args.work_id, state["status"]))
    if store.append(args.work_id, {"event_type": "resume", "at": iso(at)}, guard=lambda st: st["status"] == "paused") is None:
        print("no change: %s is no longer paused" % args.work_id)
        return 0
    print("resumed %s" % args.work_id)
    return 0


def set_report_line(report, root, pattern, line):
    """Put `line` into the report file: it replaces the first line matching `pattern`, else it is appended. False when the file
    does not exist."""
    path = Path(report)
    if not path.is_file() and not path.is_absolute():
        path = Path(root) / path
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    text = pattern.sub(line, text, count=1) if pattern.search(text) else text.rstrip("\n") + "\n\n" + line + "\n"
    path.write_text(text, encoding="utf-8")
    return True


def write_report_line(report, work_id, root):
    return set_report_line(report, root, REPORT_LINE_RE, "work_id: %s" % work_id)


def write_report_hours(report, root, template, hours):
    """The measured working time of the work, one line in the report. `template` has one `%(hours)s` (settings
    `work.report_hours_line`, e.g. "execution_hours: %(hours)s (measured)"); a line that starts the same way is replaced."""
    line = template % {"hours": hours}
    key = re.match(r"\s*([A-Za-z_][\w ]*?)\s*[:：]", line)
    pattern = re.compile(r"^%s\s*[:：].*$" % re.escape(key.group(1)), re.M) if key else HOURS_LINE_RE
    return set_report_line(report, root, pattern, line)


# ---------------------------------------------------------------- accounting

class AccountingIncomplete(Exception):
    """A required step of the accounting failed; nothing is marked `accounted`, so `account --apply` can repeat it safely
    (every ledger event has a stable id, every hook payload carries a stable event id)."""


def ai_hours_by_week(state, config):
    """{week_start_iso: {"hours", "last_end", "spans"}}: the running segments, cut at each budget-week reset."""
    out = {}
    for seg in state["segments"]:
        if not seg["end"]:
            continue
        start, end = datetime.fromisoformat(seg["start"]), datetime.fromisoformat(seg["end"])
        while start < end:
            week = ledger_mod.week_start(config, start)
            part_end = min(end, week + timedelta(days=7))
            item = out.setdefault(week.isoformat(), {"hours": 0.0, "last_end": part_end, "spans": []})
            item["hours"] += (part_end - start).total_seconds() / 3600
            item["last_end"] = max(item["last_end"], part_end)
            item["spans"].append([start.isoformat(), part_end.isoformat()])
            start = part_end
    return out


def wait_minutes_of(state, cap):
    """Minutes the person waited: each gap between two segments (pause -> resume), at most `cap` minutes per gap."""
    total = 0.0
    segs = state["segments"]
    for before, after in zip(segs, segs[1:]):
        if before["end"]:
            gap = (datetime.fromisoformat(after["start"]) - datetime.fromisoformat(before["end"])).total_seconds() / 60
            total += min(max(gap, 0.0), cap)
    return round(total, 2)


def _is_accounted(store, work_id):
    return any(e["event_type"] == "accounted" for e in store.read_events(work_id))


def account(store, state, at):
    """Add the AI time of a finished work to the budget ledger (event ids `work:<work_id>:<week>`, tokens unknown) and
    announce the waiting time of a wait-tracked work through the required hook `work.accounted`. Marks the work
    `accounted`. Returns (ai_hours, wait_minutes), or None when there is nothing to do."""
    if state["status"] not in OUTCOMES or state["parent_work_id"] or state["finished_at"] is None:
        return None  # open, interrupted (end unknown) or a child (its time is inside the parent's segments)
    if _is_accounted(store, state["work_id"]):
        return None
    ctx = store.ctx.with_now(at)
    config = ctx.config.data
    started, finished = datetime.fromisoformat(state["started_at"]), datetime.fromisoformat(state["finished_at"])
    deducted = {}
    for deduct in store.registry.deductions:     # e.g. calls to a local model that are shown separately
        for week, hours in deduct(ctx, state, started, finished).items():
            deducted[week] = deducted.get(week, 0.0) + hours
    total, ids = 0.0, []
    for week, item in sorted(ai_hours_by_week(state, config).items()):
        hours = round(max(0.0, item["hours"] - deducted.get(week, 0.0)), 5)
        total += hours
        if hours <= 0:
            continue
        week_end = datetime.fromisoformat(week) + timedelta(days=7)
        usage = make_event("work:%s:%s" % (state["work_id"], week[:10].replace("-", "")), min(item["last_end"], week_end - timedelta(seconds=1)),
                           tokens=0, execution_hours=hours, source="release_ops.work:%s" % state["work_id"], tokens_known=False,
                           basis="measured_work_record", spans=item["spans"], span_basis="measured")
        try:
            ledger_mod.write_ledger(ctx, usage)
            ids.append(usage["id"])
        except ValueError as exc:  # the same id with other numbers is already in the ledger: keep the first
            if "already exists" not in str(exc):
                raise
            print("work: ledger kept as is for %s (%s)" % (usage["id"], exc), file=sys.stderr)
    minutes = 0.0
    work_cfg = config.get("work") or {}
    if state["entrypoint"] in work_cfg.get("wait_entrypoints", []):
        cap = work_cfg.get("wait_cap_minutes", WAIT_CAP_DEFAULT)
        minutes = wait_minutes_of(state, cap) if cap else 0.0
        if minutes > 0:
            failed = store.registry.emit("work.accounted", ctx, {"work_id": state["work_id"], "entrypoint": state["entrypoint"],
                                                                 "wait_minutes": minutes, "event_id": "wait:%s" % state["work_id"]})
            if failed:
                raise AccountingIncomplete("%d hook(s) failed on work.accounted" % failed)
    store.append(state["work_id"], {"event_type": "accounted", "at": iso(at), "ai_hours": round(total, 5),
                                    "wait_minutes": minutes, "ledger_ids": ids},
                 guard=lambda st: not _is_accounted(store, state["work_id"]))
    return round(total, 5), minutes


def account_safely(store, work_id, at):
    """Never lets the accounting break the work: a failure is one line, exit 1, and `account --apply` can repeat it."""
    try:
        done = account(store, store.load(work_id), at)
    except (OSError, ValueError, KeyError, AccountingIncomplete) as exc:
        print("work: finished, but the time was not fully accounted (%s); run `release-ops work account --apply`" % exc, file=sys.stderr)
        return EXIT_NOT_SAVED
    if done:
        print("accounted: AI %.4f h to the ledger%s" % (done[0], ", wait %g min" % done[1] if done[1] else ""))
    return 0


def cmd_account(store, args, at):
    pending = []
    for state in store.all_states():
        if (state["status"] in OUTCOMES and not state["parent_work_id"]
                and not _is_accounted(store, state["work_id"])):
            pending.append(state)
    if not pending:
        print("nothing to account")
        return 0
    code = 0
    for state in pending:
        hours = elapsed_seconds(state) / 3600
        print("%s  %-11s %-14s %.4f h%s" % (state["work_id"], state["status"], state["entrypoint"], hours,
                                            "" if args.apply else "  (dry run)"))
        if args.apply:
            code = max(code, account_safely(store, state["work_id"], at))
    if not args.apply:
        print("dry run; add --apply to write these to the ledger")
    return code


def cmd_finish(store, args, at):
    state = store.load(args.work_id)
    if state["status"] not in OPEN_STATUSES:
        print("no change: %s is already %s" % (args.work_id, state["status"]))
        return 0
    event = {"event_type": "finish", "at": iso(at), "outcome": args.outcome, "note": args.note or "",
             "report_paths": list(args.report or [])}
    finished = store.append(args.work_id, event, guard=lambda st: st["status"] in OPEN_STATUSES)
    if finished is None:
        print("no change: %s was finished by another call" % args.work_id)
        return 0
    hours = round(elapsed_seconds(finished, at) / 3600, 4)
    hours_line = (store.ctx.config.get("work") or {}).get("report_hours_line")
    for report in args.report or []:
        if not write_report_line(report, args.work_id, store.ctx.root):
            print("note: report not found, work_id line not written: %s" % report, file=sys.stderr)
        elif hours_line:
            write_report_hours(report, store.ctx.root, hours_line, hours)
    print("finished %s (%s)" % (args.work_id, args.outcome))
    store.registry.emit("work.finished", store.ctx.with_now(at), {"work_id": args.work_id, "outcome": args.outcome,
                                                                 "elapsed_hours": hours, "report_paths": list(args.report or [])})
    code = account_safely(store, args.work_id, at)
    try:  # tokens and the time of turns outside any work come from the usage sources
        usage_mod.sync(store.ctx.with_now(at), store.registry)
    except (OSError, ValueError) as exc:
        print("work: usage not collected (%s)" % exc, file=sys.stderr)
    return code


def cmd_exec(store, args, at):
    command = list(getattr(args, "command", None) or [])
    if not command:
        print("work: exec needs a command after --", file=sys.stderr)
        return EXIT_BAD
    work_id = None
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            _start(store, argparse_ns(entrypoint=args.entrypoint, title=args.title or "", new=True, task=None, parent=None, force=False), at)
        lines = buf.getvalue().strip().splitlines()
        work_id = lines[-1] if lines else None
    except (RecordError, OSError) as exc:
        print("work: not started (%s); the command runs without a link" % exc, file=sys.stderr)
    env = dict(os.environ)
    if work_id:
        names = ["RELEASE_OPS_WORK_ID"] + list((store.ctx.config.get("work") or {}).get("exec_env_aliases") or [])
        env.update({n: work_id for n in names})
    rc = 127
    try:
        rc = subprocess.run(command, env=env).returncode
    except OSError as exc:
        print("work: command could not start: %s" % exc, file=sys.stderr)
    finally:
        if work_id:
            try:
                end = store.clock() if store.clock else max(at, datetime.now(at.tzinfo))   # the command took real time
                cmd_finish(store, argparse_ns(work_id=work_id, outcome="completed" if rc == 0 else "failed", report=[], note=""), end)
            except (RecordError, OSError) as exc:
                print("work: %s not finished (%s)" % (work_id, exc), file=sys.stderr)
    return rc


def argparse_ns(**kw):
    return argparse.Namespace(**kw)


def describe(state, at):
    out = dict(state)
    out["elapsed_hours"] = round(elapsed_seconds(state, at) / 3600, 4)
    out["elapsed_basis"] = "measured" if state["status"] != "interrupted" else "measured_until_last_evidence"
    return out


def cmd_status(store, args, at):
    if args.work_id:
        print(json.dumps(describe(store.load(args.work_id), at), ensure_ascii=False, indent=2))
        return 0
    open_states = [s for s in store.all_states() if s["status"] in OPEN_STATUSES]
    if not open_states:
        print("no open work")
    for s in open_states:
        print("%s  %-8s %-14s tasks=%s  last event %s" % (s["work_id"], s["status"], s["entrypoint"],
                                                          ",".join(s["task_ids"]) or "-", s["last_event_at"]))
    return 0


def cmd_list(store, args, at):
    for s in store.all_states():
        if args.all or s["status"] in OPEN_STATUSES:
            print("%s  %-11s %-14s tasks=%s parent=%s" % (s["work_id"], s["status"], s["entrypoint"],
                                                           ",".join(s["task_ids"]) or "-", s["parent_work_id"] or "-"))
    return 0


def cmd_recover(store, args, at):
    limit = timedelta(hours=args.stale_hours)
    found = 0
    for s in store.all_states():
        if s["status"] not in OPEN_STATUSES:
            continue
        idle = at - datetime.fromisoformat(s["last_event_at"])
        if idle < limit:
            continue
        found += 1
        print("stale: %s %s, last event %s (%.1f h ago)" % (s["work_id"], s["status"], s["last_event_at"], idle.total_seconds() / 3600))
        if args.apply:
            marked = store.append(s["work_id"], {"event_type": "recovered", "at": iso(at), "last_evidence_at": s["last_event_at"],
                                                 "note": "end time unknown; marked on discovery"},
                                  guard=lambda st: st["status"] in OPEN_STATUSES and at - datetime.fromisoformat(st["last_event_at"]) >= limit)
            print("  marked interrupted (finished_at unknown, discovered_at=%s); its AI time is not added to the ledger" % iso(at)
                  if marked else "  changed meanwhile; left as is")
    if not found:
        print("no stale open work")
    elif not args.apply:
        print("dry run; add --apply to mark them interrupted (nothing is stopped)")
    return 0


def cmd_summary(store, args, at):
    states = store.all_states()
    total = 0.0
    for s in states:
        hours = elapsed_seconds(s, at) / 3600
        counted = s["parent_work_id"] is None
        if counted:
            total += hours
        print("%s  %-11s %-14s %.4f h  %s" % (s["work_id"], s["status"], s["entrypoint"], hours,
                                               "counted" if counted else "child of %s (not added)" % s["parent_work_id"]))
    print("total over works without a parent: %.4f h" % total)
    return 0


COMMANDS = {"account": cmd_account, "start": cmd_start, "checkpoint": cmd_checkpoint, "pause": cmd_pause, "resume": cmd_resume,
            "finish": cmd_finish, "exec": cmd_exec, "status": cmd_status, "list": cmd_list, "recover": cmd_recover, "summary": cmd_summary}


def split_exec(argv):
    """`work exec ENTRY [--title T] -- COMMAND ...`: everything after the first `--` is the command (argparse must not see it).
    Returns (argv without the command, command)."""
    argv = list(argv)
    if "exec" in argv and "--" in argv:
        cut = argv.index("--")
        return argv[:cut], argv[cut + 1:]
    return argv, []


def add_arguments(sub):
    """The `work` sub-commands (used by release_ops.cli)."""
    p = sub.add_parser("start")
    p.add_argument("entrypoint")
    p.add_argument("--task", action="append")
    p.add_argument("--parent")
    p.add_argument("--title")
    p.add_argument("--new", action="store_true")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("checkpoint")
    p.add_argument("work_id")
    p.add_argument("--note")
    p.add_argument("--ref", action="append")
    p = sub.add_parser("pause")
    p.add_argument("work_id")
    p.add_argument("--reason")
    p = sub.add_parser("resume")
    p.add_argument("work_id")
    p = sub.add_parser("finish")
    p.add_argument("work_id")
    p.add_argument("--outcome", choices=OUTCOMES, default="completed")
    p.add_argument("--report", action="append")
    p.add_argument("--note")
    p = sub.add_parser("exec", help="run a command as one work: exec ENTRYPOINT [--title T] -- COMMAND ...")
    p.add_argument("entrypoint")
    p.add_argument("--title")
    p = sub.add_parser("status")
    p.add_argument("work_id", nargs="?")
    p = sub.add_parser("list")
    p.add_argument("--all", action="store_true")
    p = sub.add_parser("recover")
    p.add_argument("--stale-hours", type=float, default=2.0)
    p.add_argument("--apply", action="store_true")
    sub.add_parser("summary")
    p = sub.add_parser("account")
    p.add_argument("--apply", action="store_true")


def run(ctx, registry, args, id_factory=None, clock=None):
    """Run one `work` sub-command (args from add_arguments). Returns the exit code."""
    at = ctx.now
    store = Store(ctx, registry, id_factory)
    store.clock = clock
    try:
        return COMMANDS[args.work_cmd](store, args, at)
    except RecordError as exc:
        print("work: %s" % exc, file=sys.stderr)
        return EXIT_BAD
    except OSError as exc:
        print("work: record not saved (%s); the work itself is not affected" % exc, file=sys.stderr)
        return EXIT_NOT_SAVED
