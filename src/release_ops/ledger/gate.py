"""Budget gate: may a new piece of work start? Pure `decide` plus `evaluate`, which also writes the decision log.

Rules (weekly limits from `limits`, daily from `daily_limits`; `null` = unset):
- mode must be "autonomous";
- when a token limit is set, the expected tokens (2 x average of the samples x calls) must fit what is left; with the limit
  set to `null` tokens never block (the default is 100M a week and no daily limit);
- AI hours used (B = overlaps counted once when the caller supplies it, else the ledger sum A) must be below the hour limit;
- the same two checks against the daily limits when those are set.
An unreadable or failing usage source never blocks (it only adds a warning): see usage.sync.

Where the sample tokens come from (`collect_samples`), in this order:
1. `--sample` given by the caller;
2. the `samples(ctx, module)` of the usage sources that have one (the call history of this machine);
3. no such history at all (no source offers samples, or none has anything): the measured token amounts already in the ledger;
4. a machine where no source can give samples (nothing was ever sent to a model from here): the estimate is zero
   (basis `no_call_history`); the weekly limits still apply.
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
    limits = config["limits"]
    limit = limits.get("tokens")
    daily = config.get("daily_limits") or {}
    if not values and (limit is not None or daily.get("tokens") is not None):
        return {"allowed": False, "reason": "no_samples"}
    average = sum(values) / len(values) if values else 0
    expected = math.ceil(average * 2 * calls)
    reserved = sum(r["tokens"] for r in ledger.get("reservations", []))
    remaining = None if limit is None else limit - ledger["actual"]["tokens"] - reserved
    hours = limits.get("execution_hours")
    if hours_used is None:
        hours_used = ledger["actual"]["execution_hours"]
    blocked = []
    if config["mode"] != "autonomous":
        blocked.append("mode")
    if remaining is not None and remaining < expected:
        blocked.append("tokens_week")
    if hours is not None and not hours_used < hours:
        blocked.append("hours_week")
    if day_used is not None:
        if daily.get("tokens") is not None and day_used[0] + expected > daily["tokens"]:
            blocked.append("tokens_day")
        if daily.get("execution_hours") is not None and not day_used[1] < daily["execution_hours"]:
            blocked.append("hours_day")
    allowed = not blocked
    return dict(allowed=allowed, reason="ok" if allowed else "paused_or_budget_insufficient", blocked_by=blocked,
                samples=len(values), calls=calls, average_tokens=average, expected_tokens=expected,
                used_tokens=ledger["actual"]["tokens"], reserved_tokens=reserved, remaining_tokens=remaining,
                basis="historical_input_output_estimate" if values else "no_call_history")


def ledger_samples(ledger):
    """Measured token amounts already in the ledger (current week and history). Used only when the call history of this machine
    has no sample for the request; estimates and hours-only records are not samples."""
    return [e["tokens"] for e in led.all_events(ledger)
            if (e.get("basis") or "").startswith(("measured_", "reported_")) and e.get("tokens_known") is not False
            and e.get("tokens", 0) > 0]


def collect_samples(ctx, registry, module, ledger):
    """(values, basis, warnings) for a request of kind `module`. `basis` is None when the samples come from the call history."""
    values, warnings = [], []
    offering = [s for s in (registry.usage_sources if registry else []) if callable(getattr(s, "samples", None))]
    for source in offering:
        try:
            values += [v for v in source.samples(ctx, module)]
        except Exception as e:  # noqa: BLE001  a broken history must not block new work
            warnings.append("sample source %s failed: %s: %s" % (getattr(source, "name", type(source).__name__), type(e).__name__, e))
    if values:
        return values, None, warnings
    if not offering:
        return [0], "no_call_history", warnings
    from_ledger = ledger_samples(ledger)
    return from_ledger, "ledger_measured_samples" if from_ledger else None, warnings


def decisions_path(ctx):
    return ctx.state_dir / "autonomy" / "decisions.jsonl"


def evaluate(ctx, values, calls=1, hours_used=None, hours_basis=None, collection=None, ledger=None, registry=None,
             basis=None, warnings=None):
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
    if basis and "samples" in result:
        result["basis"] = basis
    warnings = list(warnings or []) + ["usage source %s failed: %s (usage may be under-counted)" % (r["source"], r["error"])
                                       for r in (collection or []) if not r["ok"]]
    estimated = sum(1 for e in led.all_events(ledger) if "spans" not in e and e["execution_hours"] > 0)
    record = {"at": ctx.now.isoformat(), "allowed": result["allowed"], "reason": result["reason"],
              "blocked_by": result.get("blocked_by", []), "basis": result.get("basis"), "calls": calls, "expected_tokens": result.get("expected_tokens"), "limits": cfg["limits"], "daily_limits": cfg.get("daily_limits"),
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


def record_usage(ctx, ledger, result, module, id, hours, tokens=None):
    """Record the call this check was made for, in the same command. Without `tokens` the amount is the estimate the check
    used (basis `average_x2_estimate`); with it, the reported amount. Repeating the same id keeps the first time (idempotent)."""
    from release_ops.ledger.events import make_event
    prior = next((e for e in led.all_events(ledger) if e["id"] == id), None)
    event = make_event(id, prior["at"] if prior else ctx.now, tokens=tokens if tokens is not None else result["expected_tokens"],
                       execution_hours=hours, source="release_ops.gate:" + module,
                       basis="reported_usage" if tokens is not None else "average_x2_estimate")
    ledger = led.write_ledger(ctx, event)
    result.update(recorded=event, used_tokens=ledger["actual"]["tokens"])
    return ledger
