"""Calendar and frequency rules: slots, pairing weeks, who is due."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Africa/Johannesburg")  # SAST, no DST

DAY_START = time(9, 0)
SLOTS_PER_DAY = 18  # 09:00-18:00 in 30-min slots
SLOT_MINUTES = 30
WEEKDAYS = range(5)  # Mon-Fri

FREQUENCIES = {
    "twice_weekly": "2 per week",
    "weekly": "Every week",
    "biweekly": "Every 2 weeks",
    "monthly": "Once a month",
    "paused": "Paused",
}


def slot_start(day: date, idx: int) -> datetime:
    base = datetime.combine(day, DAY_START, tzinfo=TZ)
    return base + timedelta(minutes=SLOT_MINUTES * idx)


def week_slots(monday: date, pattern: set[tuple[int, int]], away: set[date]) -> frozenset[datetime]:
    """Concrete free slot starts for the week starting `monday`.

    `pattern` holds (weekday 0-4, slot index 0-17) pairs from the weekly grid.
    """
    out = set()
    for weekday, idx in pattern:
        day = monday + timedelta(days=weekday)
        if day not in away:
            out.add(slot_start(day, idx))
    return frozenset(out)


def coffees_due(frequency: str, weeks_since_last: int | None) -> int:
    """How many coffees someone should get in the coming week.

    `weeks_since_last` counts pairing weeks since their last non-cancelled coffee
    (None if they have never had one).
    """
    if frequency == "twice_weekly":
        return 2
    if frequency == "weekly":
        return 1
    gap = {"biweekly": 2, "monthly": 4}.get(frequency)
    if gap is None:  # paused / unknown
        return 0
    return 1 if weeks_since_last is None or weeks_since_last >= gap else 0


def monday_of(d: date) -> date:
    return d - timedelta(days=d.weekday())


def pairing_weeks(first: date, last: date, skip: set[date]) -> list[date]:
    """Mondays from `first` to `last` inclusive, minus skipped weeks."""
    weeks, d = [], monday_of(first)
    while d <= last:
        if d not in skip:
            weeks.append(d)
        d += timedelta(weeks=1)
    return weeks


def next_pairing_week(today: date, weeks: list[date]) -> date | None:
    """The first pairing week starting after `today` (the Friday run targets it)."""
    return next((w for w in weeks if w > today), None)
