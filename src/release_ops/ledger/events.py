"""Usage events as they are stored in the weekly ledger (schema_version 2, plain dicts).

Required: id, tokens, execution_hours, at (timezone-aware ISO), source.
Optional (a v2 reader that does not know them ignores them): tokens_known (False = hours only, token total unchanged),
basis, spans (the running time spans the hours cover, [[start, end], ...]) and span_basis ("measured" | "estimated").
`id` makes recording idempotent; use a stable prefix per kind (`work:<id>:<week>`, `turn:<id>`, ...).
"""
import math
from datetime import datetime

REQUIRED = ("id", "tokens", "execution_hours", "at", "source")
OPTIONAL = ("tokens_known", "basis", "spans", "span_basis")


def make_event(id, at, tokens=0, execution_hours=0.0, source="", tokens_known=True, basis=None, spans=None, span_basis=None):
    event = {"id": id, "tokens": tokens, "execution_hours": execution_hours, "at": _iso(at), "source": source}
    if not tokens_known:
        event["tokens_known"] = False
    if basis:
        event["basis"] = basis
    if spans:
        event["spans"] = [[_iso(a), _iso(b)] for a, b in spans]
        event["span_basis"] = span_basis or "estimated"
    return event


def _iso(value):
    if value is None or isinstance(value, str):
        return value
    return value.isoformat()


def validate(event):
    for key in REQUIRED:
        if key not in event:
            raise ValueError("usage event is missing %s" % key)
    for key in ("tokens", "execution_hours"):
        v = event[key]
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
            raise ValueError("Usage must be finite and nonnegative")
    at = datetime.fromisoformat(event["at"])
    if at.tzinfo is None:
        raise ValueError("usage 'at' must be timezone-aware")
    return event


def spans_of(event):
    """([(start, end), ...], basis): the stored spans when present (measured), else estimated `at - hours .. at`."""
    from datetime import timedelta
    if event.get("spans"):
        return [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in event["spans"]], event.get("span_basis", "estimated")
    end = datetime.fromisoformat(event["at"])
    return [(end - timedelta(hours=event["execution_hours"]), end)], "estimated"
