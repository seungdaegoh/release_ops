"""Weekly usage ledger: rollover and idempotent recording (standard library only). File format: schema_version 2,
unchanged from the original tool, so existing ledgers are read as they are."""
import copy
import json
import os
import tempfile
from datetime import datetime, timedelta

from release_ops.core import tz
from release_ops.core.lock import lock_exclusive, replace_atomic, unlock
from release_ops.ledger.events import validate

EMPTY = {"schema_version": 2, "actual": {"tokens": 0, "execution_hours": 0}, "reservations": [], "events": [], "history": []}


def _same_legacy_turn(prior, usage):
    """An old transcript event can be replayed by the new collector with added span evidence."""
    if not (prior.get("source", "").split("/")[-1].startswith("session_usage.py:")
            and usage.get("source", "").startswith("release_ops_ext.claude_code:")):
        return False
    fields = ("id", "tokens", "execution_hours", "at", "basis", "cache_read_tokens")
    return all(prior.get(key) == usage.get(key) for key in fields) and prior.get("tokens_known", True) == usage.get("tokens_known", True)


def ledger_path(ctx):
    return ctx.state_dir / "autonomy" / "budget-ledger.json"


def _reset(config):
    reset = config.get("reset") or {}
    return reset.get("day", "Monday"), reset.get("time", "00:00")


def week_start(config, at):
    day, hhmm = _reset(config)
    return tz.week_start(at, config["timezone"], day, hhmm, config.get("fixed_zones"))


class ClockMovedBackwards(ValueError):
    """The clock is in a week before the one the ledger is in: nothing is rewritten."""


def transition(ledger, config, now, usage=None):
    """Return the ledger rolled to the week of `now` (history keeps every finished week) and, with `usage`, one new event."""
    result = copy.deepcopy(ledger)
    if result.get("schema_version", 2) != 2:
        raise ValueError("Unsupported ledger schema_version: %r" % result.get("schema_version"))
    start = week_start(config, now)
    current = start.isoformat()
    result.setdefault("history", [])
    if result.get("week_start") and result["week_start"] != current:
        old = datetime.fromisoformat(result["week_start"])
        if old > start:
            raise ClockMovedBackwards("Clock moved backwards; ledger unchanged")
        while old < start:
            result["history"].append({
                "week_start": old.isoformat(), "week_end": (old + timedelta(days=7)).isoformat(),
                "actual": copy.deepcopy(result["actual"]), "events": copy.deepcopy(result.get("events", [])),
                "limits": result.get("limits"), "policy_version": result.get("policy_version")})
            result["actual"] = {"tokens": 0, "execution_hours": 0}
            result["events"] = []
            old += timedelta(days=7)
    result.pop("period", None)
    result.update(schema_version=2, status="active", week_start=current, next_reset=(start + timedelta(days=7)).isoformat(),
                  policy_version=config["policy_version"], limits=dict(config["limits"]))
    # Outstanding reservations survive rollover; they are not actual consumption.
    if usage:
        validate(usage)
        all_events = result.get("events", []) + [e for h in result["history"] for e in h["events"]]
        prior = next((e for e in all_events if e["id"] == usage["id"]), None)
        if prior:
            if prior != usage and not _same_legacy_turn(prior, usage):
                raise ValueError("Usage ID already exists with different data")
            return result
        target_start = week_start(config, datetime.fromisoformat(usage["at"])).isoformat()
        target = result if target_start == current else next((h for h in result["history"] if h["week_start"] == target_start), None)
        if target is None:
            raise ValueError("Usage timestamp is outside tracked weeks")
        for key in ("tokens", "execution_hours"):
            target["actual"][key] += usage[key]
        target.setdefault("events", []).append(usage)
    return result


def read_ledger(path):
    """The ledger file, or an empty one for a fresh install."""
    if path.exists():
        ledger = json.loads(path.read_text())
        if ledger.get("schema_version", 2) != 2:
            raise ValueError("Unsupported ledger schema_version: %r" % ledger.get("schema_version"))
        return ledger
    return copy.deepcopy(EMPTY)


def write_ledger(ctx, usage=None):
    """Roll the ledger to the current week and (with `usage`) add one event, under the ledger lock. Returns the ledger."""
    path = ledger_path(ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        lock_exclusive(lock)
        try:
            ledger = read_ledger(path)
            updated = transition(ledger, ctx.config.data, ctx.now, usage)
            if updated != ledger:
                fd, temp = tempfile.mkstemp(dir=path.parent)
                try:
                    with os.fdopen(fd, "w") as out:
                        json.dump(updated, out, indent=2, ensure_ascii=True)
                        out.write("\n")
                        out.flush()
                        os.fsync(out.fileno())
                    replace_atomic(temp, path)
                finally:
                    if os.path.exists(temp):
                        os.unlink(temp)
            return updated
        finally:
            unlock(lock)


def all_events(ledger):
    return list(ledger.get("events", [])) + [e for h in ledger.get("history", []) for e in h.get("events", [])]


def used_between(ledger, low, high):
    """(tokens, hours) of the events whose `at` lies in [low, high): the daily budget is a sum over a day window."""
    tokens = hours = 0
    for e in all_events(ledger):
        at = datetime.fromisoformat(e["at"])
        if low <= at < high:
            tokens += e["tokens"] if e.get("tokens_known", True) else 0
            hours += e["execution_hours"]
    return tokens, hours
