from datetime import date, timedelta

from coffee.matching import Person, WeekInput, match_week
from coffee.schedule import (
    coffees_due,
    next_pairing_week,
    pairing_weeks,
    slot_start,
    week_slots,
)

MON = date(2026, 12, 7)
ALL = {(d, i) for d in range(5) for i in range(18)}


def person(pid, role="fellow", due=1, pattern=ALL, away=(), priority=0):
    return Person(pid, role, due, week_slots(MON, set(pattern), set(away)), priority)


def partners(matches, pid):
    return {m.b if m.a == pid else m.a for m in matches if pid in (m.a, m.b)}


def check_valid(week, matches):
    people = {p.id: p for p in week.people}
    days = {}
    for m in matches:
        a, b = people[m.a], people[m.b]
        assert m.start in a.free and m.start in b.free
        assert frozenset((m.a, m.b)) not in week.forbidden
        for pid in (m.a, m.b):
            day = (pid, m.start.date())
            assert day not in days, f"{pid} double-booked on {m.start.date()}"
            days[day] = m
    for p in week.people:
        assert len(partners(matches, p.id)) <= p.due


def test_even_group_all_matched():
    week = WeekInput([person(c) for c in "abcd"])
    matches = match_week(week)
    check_valid(week, matches)
    assert len(matches) == 2


def test_odd_group_leaves_one_out_and_priority_wins():
    week = WeekInput([person("a"), person("b"), person("c", priority=2)])
    matches = match_week(week)
    check_valid(week, matches)
    assert len(matches) == 1
    assert "c" in partners(matches, "a") | partners(matches, "b")


def test_no_overlap_no_match():
    week = WeekInput([
        person("a", pattern={(0, 0)}),
        person("b", pattern={(0, 1)}),
    ])
    assert match_week(week) == []


def test_away_dates_respected():
    week = WeekInput([
        person("a", pattern={(0, 0), (1, 0)}, away={MON}),
        person("b", pattern={(0, 0), (1, 0)}),
    ])
    (m,) = match_week(week)
    assert m.start == slot_start(MON + timedelta(days=1), 0)


def test_rm_never_with_own_fellow():
    week = WeekInput(
        [person("rm1", "rm"), person("f1")],
        forbidden={frozenset(("rm1", "f1"))},
    )
    assert match_week(week) == []


def test_prefers_new_pairs_over_repeats():
    week = WeekInput(
        [person(c) for c in "abcd"],
        met_weeks_ago={frozenset("ab"): 1, frozenset("cd"): 1},
    )
    matches = match_week(week)
    pairs = {frozenset((m.a, m.b)) for m in matches}
    assert frozenset("ab") not in pairs and frozenset("cd") not in pairs


def test_repeat_allowed_as_last_resort():
    week = WeekInput([person("a"), person("b")], met_weeks_ago={frozenset("ab"): 1})
    assert len(match_week(week)) == 1


def test_rm_rm_avoided_when_alternative_exists():
    week = WeekInput([person("r1", "rm"), person("r2", "rm"), person("f1"), person("f2")])
    pairs = {frozenset((m.a, m.b)) for m in match_week(week)}
    assert frozenset(("r1", "r2")) not in pairs


def test_twice_weekly_gets_two_partners_on_different_days():
    week = WeekInput([person("a", due=2), person("b"), person("c")])
    matches = match_week(week)
    check_valid(week, matches)
    assert partners(matches, "a") == {"b", "c"}
    assert len({m.start.date() for m in matches}) == 2


def test_twice_weekly_needs_two_free_days():
    week = WeekInput([
        person("a", due=2, pattern={(0, 0), (0, 1)}),  # Monday only
        person("b"),
        person("c"),
    ])
    matches = match_week(week)
    check_valid(week, matches)
    assert len(partners(matches, "a")) == 1


def test_due_zero_excluded():
    week = WeekInput([person("a"), person("b", due=0)])
    assert match_week(week) == []


def test_reroll_changes_result_but_stays_valid():
    week = WeekInput([person(f"p{i}") for i in range(12)])
    results = {tuple(match_week(week, seed=s)) for s in range(5)}
    for r in results:
        check_valid(week, list(r))
        assert len(r) == 6
    assert len(results) > 1


def test_realistic_cohort_is_fast_and_valid():
    import random
    import time

    rng = random.Random(1)
    people = []
    for i in range(40):
        pattern = {s for s in ALL if rng.random() < 0.3}
        role = "rm" if i < 6 else "fellow"
        people.append(person(f"p{i}", role, due=rng.choice([1, 1, 2]), pattern=pattern))
    forbidden = {frozenset((f"p{i % 6}", f"p{i}")) for i in range(6, 40)}
    week = WeekInput(people, forbidden=forbidden)
    t = time.monotonic()
    matches = match_week(week)
    assert time.monotonic() - t < 10
    check_valid(week, matches)
    assert len(matches) >= 18


def test_coffees_due():
    assert coffees_due("twice_weekly", 0) == 2
    assert coffees_due("weekly", 0) == 1
    assert coffees_due("biweekly", None) == 1
    assert coffees_due("biweekly", 1) == 0
    assert coffees_due("biweekly", 2) == 1
    assert coffees_due("monthly", 3) == 0
    assert coffees_due("monthly", 4) == 1
    assert coffees_due("paused", None) == 0


def test_pairing_weeks_skip_holiday():
    skip = {date(2026, 12, 21), date(2026, 12, 28)}
    weeks = pairing_weeks(date(2026, 12, 7), date(2027, 2, 8), skip)
    assert weeks[:3] == [date(2026, 12, 7), date(2026, 12, 14), date(2027, 1, 4)]
    assert weeks[-1] == date(2027, 2, 8)
    assert len(weeks) == 8
    # Friday Dec 18 run targets Jan 4 (skips the break)
    assert next_pairing_week(date(2026, 12, 18), weeks) == date(2027, 1, 4)
    assert next_pairing_week(date(2026, 12, 4), weeks) == date(2026, 12, 7)
