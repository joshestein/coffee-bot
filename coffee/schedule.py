"""Calendar and frequency rules: slots, pairing weeks, who is due."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Africa/Johannesburg")  # SAST, no DST

DAY_START = time(9, 0)
DAY_END = time(18, 0)
SLOT_MINUTES = 30
SLOTS_PER_DAY = (DAY_END.hour * 60 + DAY_END.minute - DAY_START.hour * 60 - DAY_START.minute) // SLOT_MINUTES
WEEKDAYS = range(5)  # Mon-Fri

# frequency -> (coffees per due week, pairing weeks between coffees)
FREQUENCIES: dict[str, tuple[int, int]] = {
    "twice_weekly": (2, 1),
    "weekly": (1, 1),
    "biweekly": (1, 2),
    "monthly": (1, 4),
    "paused": (0, 1),
}


def slot_start(day: date, idx: int) -> datetime:
    base = datetime.combine(day, DAY_START, tzinfo=TZ)
    return base + timedelta(minutes=SLOT_MINUTES * idx)


def week_slots(monday: date, pattern: set[tuple[int, int]], away: set[date]) -> frozenset[datetime]:
    """Concrete free slot starts for the week starting `monday`.

    `pattern` holds (weekday in WEEKDAYS, slot index < SLOTS_PER_DAY) pairs from the grid.
    """
    out = set()
    for weekday, idx in pattern:
        day = monday + timedelta(days=weekday)
        if day not in away:
            out.add(slot_start(day, idx))
    return frozenset(out)


def coffees_due(frequency: str, weeks_since_last: int | None) -> int:
    """How many coffees someone should get in the coming week.

    `weeks_since_last` is the number of pairing weeks since their last
    non-cancelled coffee (see `weeks_between`), or None if they've never had one.
    """
    per_week, gap = FREQUENCIES[frequency]
    return per_week if weeks_since_last is None or weeks_since_last >= gap else 0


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


def weeks_between(earlier: date, week: date, weeks: list[date]) -> int:
    """Pairing weeks from the week containing `earlier` up to `week`.

    Skipped weeks don't count, so a coffee on Dec 14 is 1 week before Jan 4.
    """
    start = monday_of(earlier)
    return sum(1 for w in weeks if start < w <= week)


def week_for_run(friday: date, weeks: list[date]) -> date | None:
    """The pairing week a Friday run books, or None if no run that Friday."""
    monday = friday + timedelta(days=3)
    return monday if monday in weeks else None
