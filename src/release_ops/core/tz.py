"""Time zones (standard library only).

Windows Python has no time zone database unless the `tzdata` package is installed. `FIXED` lists zones with a constant
offset that may be used without the database. It is empty by default: a deployment that needs a fallback passes its own
table (for example from its configuration), so this package never names a specific region.
"""
from datetime import timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FIXED = {"UTC": 0}


def zone(name, fixed=None):
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        table = FIXED if fixed is None else {**FIXED, **fixed}
        if name not in table:
            raise
        return timezone(timedelta(hours=table[name]), name)


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _hhmm(text):
    hour, minute = text.split(":")
    return int(hour), int(minute)


def day_start(now, tz_name, reset_time="00:00", fixed=None):
    """Start of the budget day containing `now` (a day runs reset_time to reset_time in the budget time zone)."""
    local = now.astimezone(zone(tz_name, fixed))
    hour, minute = _hhmm(reset_time)
    start = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return start if local >= start else start - timedelta(days=1)


def week_start(now, tz_name, reset_day="Monday", reset_time="00:00", fixed=None):
    """Start of the budget week containing `now`: the latest reset_day at reset_time in the budget time zone."""
    local = now.astimezone(zone(tz_name, fixed))
    hour, minute = _hhmm(reset_time)
    back = (local.weekday() - WEEKDAYS.index(reset_day)) % 7
    start = (local - timedelta(days=back)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return start if local >= start else start - timedelta(days=7)
