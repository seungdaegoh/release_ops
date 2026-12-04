"""AI time of a budget week (or day) as two numbers (standard library only).

  A  all AI time added together, overlaps counted every time (what the ledger's `execution_hours` sums).
  B  the wall-clock time during which at least one AI work or turn was running, overlaps counted once (union of the
     spans). B <= A. The hour limits are judged on B. A / B is the parallelism (1.0 = nothing ran at the same time).
Showing both answers "80 minutes of AI work happened in 40 minutes of the clock".

Where the spans come from, per event:
1. spans stored in the event (`spans`, written since the span fields exist): reproducible without any source;
2. a registered span resolver (callable `(ctx, event) -> [(start, end)] | None`) for older events, such as the core's own
   work-record resolver;
3. otherwise estimated as `at - hours .. at` (and counted in `estimated`).
Spans of kind "exclude" reported by registered SpanSources (for example time spent in a local model that is shown
separately) are cut out of work-record spans.
"""
from datetime import datetime, timedelta

from release_ops.core import tz
from release_ops.ledger import ledger as led
from release_ops.ledger.events import spans_of


def merge(spans):
    """Sorted, non-overlapping spans covering the same time."""
    out = []
    for start, end in sorted(s for s in spans if s[1] > s[0]):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def subtract(spans, cuts):
    """`spans` without the time covered by `cuts`."""
    cuts = merge(cuts)
    out = []
    for start, end in merge(spans):
        cursor = start
        for cut_start, cut_end in cuts:
            if cut_end <= cursor or cut_start >= end:
                continue
            if cut_start > cursor:
                out.append((cursor, cut_start))
            cursor = max(cursor, cut_end)
        if cursor < end:
            out.append((cursor, end))
    return out


def clip(spans, low, high):
    return [(max(s, low), min(e, high)) for s, e in spans if min(e, high) > max(s, low)]


def seconds(spans):
    return sum((end - start).total_seconds() for start, end in spans)


def work_resolver(ctx, event):
    """Spans of a `work:<work_id>:<week>` event from the work record (older events do not store them)."""
    event_id = str(event.get("id", ""))
    if not event_id.startswith("work:"):
        return None
    from release_ops.work.record import RecordError, Store
    try:
        state = Store(ctx).load(event_id.split(":")[1])
        return [(datetime.fromisoformat(s["start"]), datetime.fromisoformat(s["end"])) for s in state["segments"] if s.get("end")]
    except (RecordError, OSError, ValueError, KeyError):
        return None


def _is_work(event):
    return event.get("basis") == "measured_work_record" or str(event.get("id", "")).startswith("work:")


def compute_window(ctx, ledger, low, high, registry=None):
    """{a, b, parallel, events, estimated, measured} for the events whose `at` lies in [low, high)."""
    resolvers = [work_resolver] + list(getattr(registry, "span_resolvers", []))
    cuts = []
    for source in getattr(registry, "span_sources", []):
        try:
            cuts += [(s, e) for s, e, kind in source.spans(ctx, low, high) if kind == "exclude"]
        except Exception:  # noqa: BLE001  an unreadable source must not break the limit check
            continue
    cuts = clip(cuts, low, high)
    spans, a_hours, estimated, count = [], 0.0, 0, 0
    for event in led.all_events(ledger):
        hours = float(event.get("execution_hours") or 0.0)
        if hours <= 0:
            continue
        try:
            at = datetime.fromisoformat(event["at"])
        except (KeyError, ValueError):
            continue
        if not low <= at < high:
            continue
        count += 1
        a_hours += hours
        own, basis = None, None
        if event.get("spans"):
            own, basis = spans_of(event)
        else:
            for resolve in resolvers:
                try:
                    own = resolve(ctx, event)
                except Exception:  # noqa: BLE001
                    own = None
                if own:
                    basis = "measured"
                    break
        if not own:
            own, basis = spans_of({"at": event["at"], "execution_hours": hours})
        own = clip(own, low, high)
        if basis == "estimated":
            estimated += 1
        elif _is_work(event):
            own = subtract(own, cuts)
        spans.extend(own)
    b_hours = min(a_hours, seconds(merge(spans)) / 3600)
    return {"a": a_hours, "b": b_hours, "parallel": (a_hours / b_hours) if b_hours > 0 else 1.0,
            "events": count, "estimated": estimated, "measured": count - estimated}


def compute(ctx, registry=None, ledger=None):
    """{"week": {...}, "day": {...}} for the budget week and day containing ctx.now (the ledger is rolled in memory only)."""
    cfg = ctx.config.data
    if ledger is None:
        ledger = led.read_ledger(led.ledger_path(ctx))
    ledger = led.transition(ledger, cfg, ctx.now)
    wlow, whigh = datetime.fromisoformat(ledger["week_start"]), datetime.fromisoformat(ledger["next_reset"])
    dlow = tz.day_start(ctx.now, cfg["timezone"], (cfg.get("reset") or {}).get("time", "00:00"), cfg.get("fixed_zones"))
    week = compute_window(ctx, ledger, wlow, whigh, registry)
    week.update(start=ledger["week_start"], end=ledger["next_reset"])
    day = compute_window(ctx, ledger, dlow, dlow + timedelta(days=1), registry)
    day.update(start=dlow.isoformat(), end=(dlow + timedelta(days=1)).isoformat())
    return {"week": week, "day": day}
