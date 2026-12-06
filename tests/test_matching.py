import random
import time
from datetime import date, timedelta
from itertools import product

import pytest

from coffee.matching import Match, MatchingFailed, Person, WeekInput, match_week, pair_key, violations
from coffee.schedule import SLOTS_PER_DAY, WEEKDAYS, slot_start, week_slots

MON = date(2026, 12, 7)
ALL = set(product(WEEKDAYS, range(SLOTS_PER_DAY)))


def person(pid, role="fellow", due=1, pattern=ALL, away=(), priority=0):
    return Person(pid, role, due, week_slots(MON, set(pattern), set(away)), priority)


def solve(week, seed=0):
    result = match_week(week, seed=seed)
    assert violations(week, result.matches) == []
    return result


def partners(matches, pid):
    return {m.b if m.a == pid else m.a for m in matches if pid in (m.a, m.b)}


def pairs(matches):
    return {m.pair for m in matches}


def test_even_group_all_matched():
    result = solve(WeekInput([person(c) for c in "abcd"]))
    assert len(result.matches) == 2
    assert result.shortfall == {}


def test_odd_group_leaves_one_out_and_priority_wins():
    result = solve(WeekInput([person("a"), person("b"), person("c", priority=2)]))
    assert len(result.matches) == 1
    assert "c" in partners(result.matches, "a") | partners(result.matches, "b")
    assert len(result.shortfall) == 1 and "c" not in result.shortfall


def test_no_overlap_no_match():
    result = solve(WeekInput([person("a", pattern={(0, 0)}), person("b", pattern={(0, 1)})]))
    assert result.matches == []
    assert result.shortfall == {"a": 1, "b": 1}


def test_away_dates_respected():
    week = WeekInput(
        [
            person("a", pattern={(0, 0), (1, 0)}, away={MON}),
            person("b", pattern={(0, 0), (1, 0)}),
        ]
    )
    (m,) = solve(week).matches
    assert m.start == slot_start(MON + timedelta(days=1), 0)


def test_rm_never_with_own_fellow():
    week = WeekInput([person("rm1", "rm"), person("f1")], forbidden={pair_key("rm1", "f1")})
    assert solve(week).matches == []


def test_prefers_new_pairs_over_repeats():
    week = WeekInput(
        [person(c) for c in "abcd"],
        met_weeks_ago={pair_key("a", "b"): 1, pair_key("c", "d"): 1},
    )
    assert pairs(solve(week).matches).isdisjoint({pair_key("a", "b"), pair_key("c", "d")})


def test_repeat_allowed_as_last_resort():
    week = WeekInput([person("a"), person("b")], met_weeks_ago={pair_key("a", "b"): 1})
    assert len(solve(week).matches) == 1


def test_rm_rm_avoided_when_alternative_exists():
    week = WeekInput([person("r1", "rm"), person("r2", "rm"), person("f1"), person("f2")])
    assert pair_key("r1", "r2") not in pairs(solve(week).matches)


def only_pairs(people, allowed):
    """Forbidden set that leaves only the `allowed` (a, b) pairs able to meet."""
    ids = [p.id for p in people]
    every = {pair_key(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :]}
    return every - {pair_key(*p) for p in allowed}


def test_coverage_beats_novelty():
    # Path p0-p1-...-p9. Matching everyone needs the 5 repeats (p0p1, p2p3, ...);
    # the 4 new pairs in between would leave p0 and p9 out.
    ids = [f"p{i}" for i in range(10)]
    people = [person(i) for i in ids]
    path = list(zip(ids, ids[1:]))
    week = WeekInput(
        people,
        forbidden=only_pairs(people, path),
        met_weeks_ago={pair_key(*path[i]): 1 for i in range(0, 9, 2)},
    )
    result = solve(week)
    assert len(result.matches) == 5 and result.shortfall == {}


def test_priority_beats_novelty():
    # b missed out last week and met a 2 weeks ago; c never met a.
    people = [person("a"), person("b", priority=1), person("c")]
    week = WeekInput(people, forbidden=only_pairs(people, ["ab", "ac"]), met_weeks_ago={pair_key("a", "b"): 2})
    assert pairs(solve(week).matches) == {pair_key("a", "b")}


def test_novelty_beats_rm_rm():
    # 8-cycle r1-r2-f2-f3-r3-r4-f4-f1-r1 has two full schedules: all new with
    # two RM<->RM pairs, or all mixed with one repeat (r1f1).
    ids = ["r1", "r2", "f2", "f3", "r3", "r4", "f4", "f1"]
    people = [person(i, "rm" if i[0] == "r" else "fellow") for i in ids]
    cycle = list(zip(ids, ids[1:] + ids[:1]))
    week = WeekInput(people, forbidden=only_pairs(people, cycle), met_weeks_ago={pair_key("r1", "f1"): 2})
    assert pairs(solve(week).matches) == {pair_key(*p) for p in cycle[::2]}


def test_recency_beats_rm_rm():
    # Both schedules have one repeat: f1f2 met 5 weeks ago (with r1r2), r1f1 met last week.
    people = [person("r1", "rm"), person("r2", "rm"), person("f1"), person("f2")]
    week = WeekInput(
        people,
        forbidden=only_pairs(people, [("r1", "r2"), ("f1", "f2"), ("r1", "f1"), ("r2", "f2")]),
        met_weeks_ago={pair_key("f1", "f2"): 5, pair_key("r1", "f1"): 1},
    )
    assert pairs(solve(week).matches) == {pair_key("r1", "r2"), pair_key("f1", "f2")}


def test_timeout_raises_matching_failed():
    week = WeekInput([person(f"p{i}") for i in range(10)])
    with pytest.raises(MatchingFailed):
        match_week(week, time_limit_s=0.0)


def test_twice_weekly_gets_two_partners_on_different_days():
    matches = solve(WeekInput([person("a", due=2), person("b"), person("c")])).matches
    assert partners(matches, "a") == {"b", "c"}
    assert len({m.start.date() for m in matches}) == 2


def test_twice_weekly_needs_two_free_days():
    # a is free Monday only, so can meet b or c but not both.
    week = WeekInput(
        [
            person("a", due=2, pattern={(0, 0), (0, 1)}),
            person("b", pattern={(0, 0)}),
            person("c", pattern={(0, 1)}),
        ]
    )
    result = solve(week)
    assert len(partners(result.matches, "a")) == 1
    assert result.shortfall["a"] == 1


def test_due_zero_excluded():
    assert solve(WeekInput([person("a"), person("b", due=0)])).matches == []


def test_reroll_changes_result_but_stays_valid():
    week = WeekInput([person(f"p{i}") for i in range(12)])
    results = {tuple(solve(week, seed=s).matches) for s in range(5)}
    assert all(len(r) == 6 for r in results)
    assert len(results) > 1


def test_violations_catches_breaches():
    a, b = person("a", pattern={(0, 0)}), person("b", pattern={(0, 0)})
    week = WeekInput([a, b], forbidden={pair_key("a", "b")})

    bad = [Match("a", "b", slot_start(MON, 0)), Match("a", "b", slot_start(MON, 5))]
    problems = violations(week, bad)
    assert any("forbidden" in p for p in problems)
    assert any("not free" in p for p in problems)
    assert any("two coffees" in p for p in problems)
    assert any("meets twice" in p for p in problems)


def test_realistic_cohort_is_fast_and_valid():
    rng = random.Random(1)
    people = []
    for i in range(40):
        pattern = {s for s in ALL if rng.random() < 0.3}
        role = "rm" if i < 6 else "fellow"
        people.append(person(f"p{i}", role, due=rng.choice([1, 1, 2]), pattern=pattern))
    forbidden = {pair_key(f"p{i % 6}", f"p{i}") for i in range(6, 40)}
    t = time.monotonic()
    result = solve(WeekInput(people, forbidden=forbidden))
    assert time.monotonic() - t < 5
    assert len(result.matches) >= 18
