from datetime import date, datetime

from coffee.schedule import (
    SLOTS_PER_DAY,
    TZ,
    coffees_due,
    pairing_weeks,
    week_for_run,
    weeks_between,
)

SKIP = {date(2026, 12, 21), date(2026, 12, 28)}
WEEKS = pairing_weeks(date(2026, 12, 7), date(2027, 2, 8), SKIP)


def test_slots_per_day():
    assert SLOTS_PER_DAY == 18


def test_coffees_due():
    assert coffees_due("twice_weekly", 1) == 2
    assert coffees_due("weekly", 1) == 1
    assert coffees_due("weekly", None) == 1
    assert coffees_due("weekly", 0) == 0  # already has one in the target week
    assert coffees_due("biweekly", None) == 1
    assert coffees_due("biweekly", 1) == 0
    assert coffees_due("biweekly", 2) == 1
    assert coffees_due("monthly", 3) == 0
    assert coffees_due("monthly", 4) == 1
    assert coffees_due("paused", None) == 0


def test_pairing_weeks_skip_holiday():
    assert WEEKS[:3] == [date(2026, 12, 7), date(2026, 12, 14), date(2027, 1, 4)]
    assert WEEKS[-1] == date(2027, 2, 8)
    assert len(WEEKS) == 8


def test_week_for_run():
    assert week_for_run(date(2026, 12, 4), WEEKS) == date(2026, 12, 7)
    assert week_for_run(date(2026, 12, 18), WEEKS) is None  # Dec 21 skipped
    assert week_for_run(date(2027, 1, 1), WEEKS) == date(2027, 1, 4)
    assert week_for_run(date(2027, 2, 12), WEEKS) is None  # after last week
    assert week_for_run(date(2026, 12, 3), WEEKS) == date(2026, 12, 7)  # manual Thu run
    assert week_for_run(date(2026, 12, 5), WEEKS) == date(2026, 12, 7)  # catch-up Sat


def test_weeks_between_ignores_skipped_weeks():
    assert weeks_between(date(2026, 12, 16), date(2027, 1, 4), WEEKS) == 1
    assert weeks_between(date(2026, 12, 8), date(2026, 12, 14), WEEKS) == 1
    assert weeks_between(date(2026, 12, 8), date(2027, 1, 11), WEEKS) == 3
    assert weeks_between(datetime(2026, 12, 16, 10, 30, tzinfo=TZ), date(2027, 1, 4), WEEKS) == 1
