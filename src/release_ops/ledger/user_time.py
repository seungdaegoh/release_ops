"""Human time budget: how long a person spends in attended steps; warns near the limit and stops at it.

Steps are `attended` (a person is present: start / check / stop) or `autonomous` (the AI works alone: `call` only). Commands (see `run`): start / check / stop / call / ack / status / add / seal. Exit codes: 0 = go, 4 = near the limit (ask the
person first, then `ack`), 3 = limit reached (save and leave), 1 = bad step, 2 = nothing to stop.

- Limits are always on; there is no switch (D16). The defaults are 90 minutes a day and 420 a week. A limit set to `null`
  does not exist, so with both `null` time is only recorded and shown. A legacy `enabled` key is ignored (`release-ops doctor` warns).
- `block_cooldown_minutes` (default `null` = off, D17): a `start` refused for a reached limit records the block time T in
  <folder>/limit-block.json. Starts within the cooldown after T are refused again (exit 3, same T). The first start after it runs
  temporarily with a warning (the session is marked `granted`; `check` does not stop it); its `stop` (or a later stale close)
  clears the block, and if the limit still stands the next start is blocked again from its own time.
- A day and a week reset like the usage budget (settings `reset`): the day runs reset.time to reset.time.
- Every `start` or `call` charges `call_minutes`; a timed session is wall-clock from `start` to `stop`. A session that was
  never stopped is closed at the next `start` with 0 minutes (its end is unknown).
- Watched files (registered `WatchedFile` plug-ins): an step seals the file's sha256 when it ends; if the file differs at
  the next `start`/`call`, something else changed it and `external_change_minutes` is charged once per change.
- Activation checks (registered `ActivationCheck` plug-ins): when one says "not active" nothing is recorded or checked.
- Step kinds come from settings (`attended`, `autonomous`, `manual_only`) and from registered cycles (`registry.cycles`).
- Waiting time announced by a finished work (hook `work.accounted`) can be added with `add_wait` (idempotent by event id).
Files (folder name = setting `user_time.folder`): <state>/<folder>/ledger.json, todo-free seals in seals.json,
sessions in <state>/timers/<prefix><step>.json. Event ids start with setting `user_time.id_prefix`.
"""
import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from release_ops.core import tz
from release_ops.core.lock import lock_exclusive, replace_atomic, unlock
from release_ops.ledger import ledger as led

EXIT_LIMIT = 3
EXIT_NEAR = 4
DEFAULTS = {"daily_minutes": 90, "weekly_minutes": 420, "call_minutes": 1, "warn_before_minutes": 10,
            "attended": [], "autonomous": [], "manual_only": [], "external_change_minutes": 10,
            "folder": "user-time", "session_prefix": "user-", "id_prefix": "user",
            "external_label": "external-change", "block_cooldown_minutes": None}   # id fragment and mode of a charge for a watched-file change

MESSAGES = {
    "invalid": "%(step)s is not valid for %(cmd)s (attended: %(attended)s; autonomous: %(autonomous)s)",
    "near": "Time limit is near: %(items)s. If you continue, the step ends with a warning as soon as the limit is reached. "
            "Ask the person to choose continue or stop. On continue run `ack` and go on; otherwise save and end.",
    "reached": "Time limit reached: %(reasons)s. The daily limit reopens at %(next_day)s and the weekly limit at %(next_week)s. "
               "Save any work in progress and end this step.",
    "external": "note: %(path)s was changed outside the attended steps; %(minutes)g min charged",
    "external_note": "%(path)s changed outside attended steps",
    "blocked": "Time limit reached: %(reasons)s. Blocked at T = %(blocked_at)s; try again after %(retry_at)s. "
               "The daily limit reopens at %(next_day)s and the weekly limit at %(next_week)s.",
    "granted": "Time limit used up: %(reasons)s. The cooldown is over, so this step runs temporarily. The next start is blocked again "
               "while the limit stands. The daily limit reopens at %(next_day)s and the weekly limit at %(next_week)s.",
    "inactive": "user_time is inactive: %(reason)s",
    "today": "today", "week": "this week",
}


def deep_settings(ctx, override=None):
    s = dict(DEFAULTS)
    s.update(ctx.config.get("user_time") or {})
    s.update(override or {})
    return s


def _atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2, ensure_ascii=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        replace_atomic(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def digest_of(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


class Store:
    def __init__(self, ctx, settings):
        self.settings = settings
        self.ledger = ctx.state_dir / settings["folder"] / "ledger.json"
        self.timers = ctx.state_dir / "timers"

    def lock(self):
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        handle = self.ledger.with_suffix(".lock").open("a")
        lock_exclusive(handle)
        return handle

    def data(self):
        try:
            data = json.loads(self.ledger.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        data.setdefault("schema_version", 1)
        data.setdefault("events", [])
        data.setdefault("acks", [])
        return data

    def events(self):
        return self.data()["events"]

    def acks(self):
        return self.data()["acks"]

    def append(self, event):
        data = self.data()
        if any(e["id"] == event["id"] for e in data["events"]):
            return False
        data["events"].append(event)
        _atomic_write(self.ledger, data)
        return True

    def add_acks(self, keys):
        data = self.data()
        data["acks"] = sorted(set(data["acks"]) | set(keys))
        _atomic_write(self.ledger, data)

    @property
    def seal_path(self):
        return self.ledger.parent / "seals.json"

    def seals(self):
        try:
            return json.loads(self.seal_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def seal(self, path, step, now):
        digest = digest_of(path)
        if digest is None:
            return
        seals = self.seals()
        seals[str(path)] = {"sha256": digest, "sealed_at": now.isoformat(timespec="seconds"), "step": step}
        _atomic_write(self.seal_path, seals)

    @property
    def block_path(self):
        return self.ledger.parent / "limit-block.json"

    def block(self):
        try:
            return json.loads(self.block_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def write_block(self, data):
        _atomic_write(self.block_path, data)

    def clear_block(self):
        self.block_path.unlink(missing_ok=True)

    def session_path(self, step):
        return self.timers / (self.settings["session_prefix"] + step + ".json")

    def sessions(self):
        """Every timed session that was started and not stopped: [(step, session)], oldest first."""
        found = []
        prefix = self.settings["session_prefix"]
        for path in self.timers.glob(prefix + "*.json"):
            try:
                found.append((path.name[len(prefix):-len(".json")], json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                continue
        return sorted(found, key=lambda item: item[1].get("started", ""))

    def session(self, step):
        try:
            return json.loads(self.session_path(step).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


def usage(events, ctx, now, extra_minutes=0.0):
    """Minutes counted today and this week; extra_minutes is the still-open session, counted in both."""
    cfg = ctx.config.data
    d0 = tz.day_start(now, cfg["timezone"], (cfg.get("reset") or {}).get("time", "00:00"), cfg.get("fixed_zones"))
    w0 = led.week_start(cfg, now)
    day = week = 0.0
    for e in events:
        end = datetime.fromisoformat(e["ended"])
        if end >= w0:
            week += e["minutes"]
        if end >= d0:
            day += e["minutes"]
    return round(day + extra_minutes, 2), round(week + extra_minutes, 2)


def _day_start(ctx, now):
    cfg = ctx.config.data
    return tz.day_start(now, cfg["timezone"], (cfg.get("reset") or {}).get("time", "00:00"), cfg.get("fixed_zones"))


def _elapsed(session, now):
    started = datetime.fromisoformat(session["started"])
    return started, round(max((now - started).total_seconds() / 60, 0.0), 2)


class Result:
    def __init__(self):
        self.code, self.out, self.err = 0, [], []

    def finish(self, code):
        self.code = code
        return self


def run(ctx, registry, cmd, step=None, mode=None, minutes=None, note=None, settings=None, messages=None):
    """One command. Returns a Result (code, out lines, err lines). `settings`/`messages` let a plug-in keep its own wording."""
    s = deep_settings(ctx, settings)
    m = dict(MESSAGES, **(messages or {}))
    now = ctx.now
    res = Result()
    attended = list(s["attended"]) + [st.name for c in registry.cycles for st in c.steps if st.kind == "attended"]
    autonomous = list(s["autonomous"]) + [st.name for c in registry.cycles for st in c.steps if st.kind == "autonomous"]
    kind = "attended" if step in attended else ("autonomous" if step in autonomous else None)

    def counted(active):
        """The one place the hook is emitted. Every payload has the same keys (see DESIGN 11.5)."""
        registry.emit("step.counted", ctx, {"step": step, "kind": kind, "action": cmd, "mode": mode, "active": active})

    for check in registry.activation_checks:
        active, reason = check.is_active(ctx)
        if not active:
            if cmd in ("status", "add"):
                res.out.append(m["inactive"] % {"reason": reason})
            if cmd in ("start", "call"):
                counted(False)
            return res.finish(0)
    store = Store(ctx, s)
    manual_only = s["manual_only"]
    watched = [p for w in registry.watched_files for p in w.paths(ctx)]
    stamp = now.isoformat(timespec="seconds")
    pre = s["id_prefix"]

    if cmd == "call":
        valid = step in autonomous
    elif cmd == "seal":
        valid = step in attended or step in autonomous
    elif cmd == "add":
        valid = step in attended or step in manual_only
    elif cmd in ("start", "check", "stop"):
        valid = step in attended
    else:
        valid = True
    if not valid:
        res.err.append(m["invalid"] % {"step": step, "cmd": cmd, "attended": ", ".join(attended), "autonomous": ", ".join(autonomous)})
        return res.finish(1)
    if cmd in ("start", "call"):
        counted(True)

    def exceeded(day, week):
        out = []
        for key, used, label in (("daily_minutes", day, m["today"]), ("weekly_minutes", week, m["week"])):
            limit = s.get(key)
            if limit is not None and used >= limit:
                out.append("%s %.1f/%g min" % (label, used, limit))
        return out

    def near(day, week):
        warn = s.get("warn_before_minutes")
        if not warn:
            return []
        items = []
        for key, used, label, start in (("daily_minutes", day, m["today"], _day_start(ctx, now)),
                                        ("weekly_minutes", week, m["week"], led.week_start(ctx.config.data, now))):
            limit = s.get(key)
            ack = "%s:%s" % (key, start.isoformat())
            if limit is not None and limit - warn <= used < limit and ack not in store.acks():
                items.append((ack, "%s %.1f/%g min (%g min left)" % (label, used, limit, limit - used)))
        return items

    def reached_text(reasons):
        nd = _day_start(ctx, now) + timedelta(days=1)
        nw = led.week_start(ctx.config.data, now) + timedelta(days=7)
        return m["reached"] % {"reasons": " · ".join(reasons), "next_day": nd.strftime("%m-%d %H:%M"), "next_week": nw.strftime("%m-%d %H:%M")}

    def near_text(items):
        return m["near"] % {"items": " · ".join(t for _, t in items)}

    def blocked_text(reasons, blocked_at, retry_at):
        nd = _day_start(ctx, now) + timedelta(days=1)
        nw = led.week_start(ctx.config.data, now) + timedelta(days=7)
        key = "granted" if retry_at is None else "blocked"
        return m[key] % {"reasons": " · ".join(reasons), "blocked_at": blocked_at.strftime("%m-%d %H:%M") if blocked_at else "",
                         "retry_at": retry_at.strftime("%m-%d %H:%M") if retry_at else "", "next_day": nd.strftime("%m-%d %H:%M"),
                         "next_week": nw.strftime("%m-%d %H:%M")}

    def limit_gate(reasons):
        """A start while a limit stands: (exit code, text, granted). Only with `block_cooldown_minutes`; otherwise a plain refusal."""
        cool = s.get("block_cooldown_minutes")
        if not cool:
            return EXIT_LIMIT, reached_text(reasons), False
        block = store.block()
        if block and block.get("granted"):
            return 0, blocked_text(reasons, None, None), True
        if block:
            at = datetime.fromisoformat(block["blocked_at"])
            if now < at + timedelta(minutes=cool):
                return EXIT_LIMIT, blocked_text(reasons, at, at + timedelta(minutes=cool)), False
            block["granted"] = True
            store.write_block(block)
            return 0, blocked_text(reasons, None, None), True
        store.write_block({"blocked_at": stamp, "reasons": reasons, "granted": False})
        return EXIT_LIMIT, blocked_text(reasons, now, now + timedelta(minutes=cool)), False

    def charge_call():
        store.append({"id": "%s:call:%s:%s" % (pre, step, stamp), "skill": step, "mode": "call", "started": stamp, "ended": stamp,
                      "minutes": s["call_minutes"], "stale": False})

    def record(sess, stale=False):
        started, mins = _elapsed(sess, now)
        mins = 0.0 if stale else mins
        store.append({"id": "%s:%s:%s" % (pre, step, sess["started"]), "skill": step, "mode": sess.get("mode"), "started": sess["started"],
                      "ended": stamp, "minutes": mins, "stale": stale})
        store.session_path(step).unlink(missing_ok=True)
        return mins

    def check_watched():
        mins = s.get("external_change_minutes") or 0
        for path in watched:
            digest, seal = digest_of(path), store.seals().get(str(path))
            if digest is None or seal is None or seal["sha256"] == digest:
                if seal is None:
                    store.seal(path, step, now)
                continue
            if mins:
                store.append({"id": "%s:%s:%s" % (pre, s["external_label"], digest), "skill": step, "mode": "external-" + s["external_label"].replace("external-", ""), "started": stamp,
                              "ended": stamp, "minutes": mins, "stale": False, "note": m["external_note"] % {"path": path}})
                res.err.append(m["external"] % {"path": Path(path).name, "minutes": mins})
            store.seal(path, step, now)

    def seal_all():
        for path in watched:
            store.seal(path, step, now)

    h = store.lock()
    try:
        events = store.events()
        if cmd == "status":
            day, week = usage(events, ctx, now)
            res.out.append(json.dumps({"used_minutes": {"day": day, "week": week},
                                       "limits": {"daily_minutes": s.get("daily_minutes"), "weekly_minutes": s.get("weekly_minutes")}}, ensure_ascii=False))
            return res.finish(0)
        if cmd == "add":
            if minutes < 0:
                res.err.append("--minutes must not be negative")
                return res.finish(1)
            store.append({"id": "%s:manual:%s:%s" % (pre, step, stamp), "skill": step, "mode": "manual", "started": stamp, "ended": stamp,
                          "minutes": minutes, "stale": False, "note": note})
            res.out.append("added %g minutes" % minutes)
            return res.finish(0)
        if cmd == "ack":
            sessions = [x for x in (store.session(k) for k in attended) if x]
            extra = max([_elapsed(x, now)[1] for x in sessions], default=0.0)
            day, week = usage(events, ctx, now, extra)
            items = near(day, week)
            store.add_acks([k for k, _ in items])
            res.out.append("acknowledged %d warning(s)" % len(items))
            return res.finish(0)
        if cmd == "call":
            check_watched()
            charge_call()
            day, week = usage(store.events(), ctx, now)
            reasons = exceeded(day, week)
            if reasons:
                res.out.append(reached_text(reasons))
            return res.finish(0)
        if cmd == "seal":
            seal_all()
            return res.finish(0)
        session = store.session(step)
        if cmd == "start":
            if session:   # an earlier session was never stopped: count it as 0 minutes, then go on
                if session.get("granted"):
                    store.clear_block()
                record(session, stale=True)
            check_watched()
            day, week = usage(store.events(), ctx, now)
            reasons = exceeded(day, week)
            granted = False
            if reasons:
                code, text, granted = limit_gate(reasons)
                res.out.append(text)
                if code:
                    return res.finish(code)
            else:
                store.clear_block()
                items = near(day, week)
                if items:
                    res.out.append(near_text(items))
                    return res.finish(EXIT_NEAR)
            charge_call()
            store.timers.mkdir(parents=True, exist_ok=True)
            store.session_path(step).write_text(json.dumps({"skill": step, "mode": mode, "started": stamp, "granted": granted}) + "\n", encoding="utf-8")
            return res.finish(0)
        if cmd == "check":
            extra = _elapsed(session, now)[1] if session else 0.0
            day, week = usage(events, ctx, now, extra)
            reasons = exceeded(day, week)
            if reasons and not (session and session.get("granted")):   # a temporary run goes on until it stops
                res.out.append(reached_text(reasons))
                return res.finish(EXIT_LIMIT)
            items = near(day, week)
            if items:
                res.out.append(near_text(items))
                return res.finish(EXIT_NEAR)
            return res.finish(0)
        if cmd == "stop":
            if not session:
                res.err.append("no open %s session; nothing recorded" % step)
                return res.finish(2)
            mins = record(session)
            if session.get("granted"):
                store.clear_block()   # the temporary run is over: the next start is judged again
            seal_all()
            day, week = usage(store.events(), ctx, now)
            reasons = exceeded(day, week)
            res.out.append("recorded %.1f minutes" % mins)
            if reasons:
                res.out.append(reached_text(reasons))
            return res.finish(0)
        return res.finish(1)
    finally:
        unlock(h)
        h.close()


def add_wait(ctx, step, minutes, event_id, note, settings=None):
    """Record waiting time announced by a finished work. Idempotent by `event_id` (a repeated hook call adds nothing)."""
    s = deep_settings(ctx, settings)
    store = Store(ctx, s)
    stamp = ctx.now.isoformat(timespec="seconds")
    h = store.lock()
    try:
        return store.append({"id": "%s:%s" % (s["id_prefix"], event_id), "skill": step, "mode": "manual", "started": stamp, "ended": stamp,
                             "minutes": minutes, "stale": False, "note": note})
    finally:
        unlock(h)
        h.close()
