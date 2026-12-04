"""Budget gate: may a new piece of work start? Pure `decide` plus `evaluate`, which also writes the decision log.

Rules (weekly limits from `limits`, daily from `daily_limits`; `null` = unset):
- mode must be "autonomous";
- a token limit must be set and the expected tokens (2 x average of the samples x calls) must fit what is left;
- AI hours used (B = overlaps counted once when the caller supplies it, else the ledger sum A) must be below the hour limit;
- the same two checks against the daily limits when those are set.
An unreadable or failing usage source never blocks (it only adds a warning): see usage.sync.
"""
import json
import math

from release_ops.ledger import ai_time
from release_ops.ledger import ledger as led
from release_ops.core import tz


def decide(config, ledger, values, calls=1, hours_used=None, day_used=None):
    """`config`: needs mode, limits (raw tokens), optional daily_limits. `day_used`: (tokens, hours) of today, or None."""
    if calls < 1:
        raise ValueError("calls must be positive")
    if not values:
        return {"allowed": False, "reason": "no_samples"}
    average = sum(values) / len(values)
    expected = math.ceil(average * 2 * calls)
    reserved = sum(r["tokens"] for r in ledger.get("reservations", []))
    limits = config["limits"]
    limit = limits.get("tokens")
    remaining = None if limit is None else limit - ledger["actual"]["tokens"] - reserved
    hours = limits.get("execution_hours")
    if hours_used is None:
        hours_used = ledger["actual"]["execution_hours"]
    blocked = []
    if config["mode"] != "autonomous":
        blocked.append("mode")
    if remaining is None:
        blocked.append("tokens_unset")
    elif remaining < expected:
        blocked.append("tokens_week")
    if hours is not None and not hours_used < hours:
        blocked.append("hours_week")
    daily = config.get("daily_limits") or {}
    if day_used is not None:
        if daily.get("tokens") is not None and day_used[0] + expected > daily["tokens"]:
            blocked.append("tokens_day")
        if daily.get("execution_hours") is not None and not day_used[1] < daily["execution_hours"]:
            blocked.append("hours_day")
    allowed = not blocked
    return dict(allowed=allowed, reason="ok" if allowed else "paused_or_budget_insufficient", blocked_by=blocked,
                samples=len(values), calls=calls, average_tokens=average, expected_tokens=expected,
                used_tokens=ledger["actual"]["tokens"], reserved_tokens=reserved, remaining_tokens=remaining,
                basis="historical_input_output_estimate")


def decisions_path(ctx):
    return ctx.state_dir / "autonomy" / "decisions.jsonl"


def evaluate(ctx, values, calls=1, hours_used=None, hours_basis=None, collection=None, ledger=None, registry=None):
    """Decide on the current ledger and append one line to the decision log: why it was allowed or blocked, with the
    settings that were in force. `collection` is the usage.sync report; a failed source adds a warning, never a block."""
    ledger = ledger or led.write_ledger(ctx)
    cfg = ctx.config.data
    times = None
    try:                        # hours are judged on B (overlaps once); A is the fallback when B cannot be computed
        times = ai_time.compute(ctx, registry, ledger)
    except Exception:  # noqa: BLE001
        times = None
    if hours_used is None and times is not None:
        hours_used, hours_basis = times["week"]["b"], "B"
    hours_basis = hours_basis or "A"
    day_low = tz.day_start(ctx.now, cfg["timezone"], (cfg.get("reset") or {}).get("time", "00:00"), cfg.get("fixed_zones"))
    from datetime import timedelta
    day_used = led.used_between(ledger, day_low, day_low + timedelta(days=1)) if cfg.get("daily_limits") else None
    if day_used is not None and times is not None:
        day_used = (day_used[0], times["day"]["b"])
    result = decide(cfg, ledger, values, calls, hours_used, day_used)
    warnings = ["usage source %s failed: %s (usage may be under-counted)" % (r["source"], r["error"])
                for r in (collection or []) if not r["ok"]]
    estimated = sum(1 for e in led.all_events(ledger) if "spans" not in e and e["execution_hours"] > 0)
    record = {"at": ctx.now.isoformat(), "allowed": result["allowed"], "reason": result["reason"],
              "blocked_by": result.get("blocked_by", []), "limits": cfg["limits"], "daily_limits": cfg.get("daily_limits"),
              "policy_version": cfg["policy_version"], "config_sources": [[l, str(p) if p else None] for l, p in ctx.config.sources],
              "week_start": ledger.get("week_start"), "used_tokens": ledger["actual"]["tokens"],
              "hours_used": hours_used if hours_used is not None else ledger["actual"]["execution_hours"], "hours_basis": hours_basis,
              "day_used": list(day_used) if day_used else None, "events_without_stored_span": estimated, "ai_time": times,
              "collection": collection or [], "warnings": warnings}
    path = decisions_path(ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, sort_keys=True, ensure_ascii=True) + "\n")
    result["warnings"] = warnings
    return result
