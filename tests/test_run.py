from datetime import date, datetime, timedelta
from itertools import product

import pytest

from coffee import run
from coffee.db import DB
from coffee.schedule import SLOTS_PER_DAY, TZ, WEEKDAYS, pairing_weeks

WEEKS = pairing_weeks(date(2026, 12, 7), date(2027, 2, 8), {date(2026, 12, 21), date(2026, 12, 28)})
W1, W2 = date(2026, 12, 7), date(2026, 12, 14)
FRI = datetime(2026, 12, 4, 10, 0, tzinfo=TZ)
ALL = set(product(WEEKDAYS, range(SLOTS_PER_DAY)))


@pytest.fixture
def db(tmp_path):
    return DB(str(tmp_path / "t.db"))


def add(db, sid, role="fellow", rm=None, pattern=ALL, freq="weekly", joined=True):
    db.upsert_person(sid, sid.upper(), f"{sid}@x.org", role, rm)
    db.set_availability(sid, pattern, set(), FRI)
    db.update_person(sid, FRI, joined=int(joined), frequency=freq)


def pairs(coffees):
    return {frozenset((c["a"], c["b"])) for c in coffees}


def test_propose_and_send(db):
    for s in "abcd":
        add(db, s)
    proposed = run.propose(db, W1, WEEKS, FRI)
    assert len(proposed) == 2
    booked, missed = run.send(db, W1)
    assert len(booked) == 2 and missed == []
    assert db.round(W1)["status"] == "sent"
    with pytest.raises(ValueError):
        run.propose(db, W1, WEEKS, FRI)


def test_rm_not_matched_with_own_fellow(db):
    add(db, "rm", role="rm")
    add(db, "f", rm="rm")
    assert run.propose(db, W1, WEEKS, FRI) == []


def test_unjoined_and_paused_excluded(db):
    add(db, "a")
    add(db, "b", joined=False)
    add(db, "c")
    db.update_person("c", FRI, paused=1)
    assert run.propose(db, W1, WEEKS, FRI) == []


def test_missed_out_raises_priority_and_resets(db):
    for s in "abc":
        add(db, s)
    run.propose(db, W1, WEEKS, FRI)
    _, missed = run.send(db, W1)
    assert len(missed) == 1
    assert db.person(missed[0])["priority"] == 1
    # Next week the person who missed out is matched first, and their priority resets.
    run.propose(db, W2, WEEKS, FRI + timedelta(days=7))
    run.send(db, W2)
    assert db.person(missed[0])["priority"] == 0


def test_history_avoids_repeats(db):
    for s in "abcd":
        add(db, s)
    run.propose(db, W1, WEEKS, FRI)
    run.send(db, W1)
    first = pairs(db.coffees(W1, "booked"))
    run.propose(db, W2, WEEKS, FRI + timedelta(days=7))
    assert pairs(db.coffees(W2, "proposed")).isdisjoint(first)


def test_reroll_avoids_last_proposal(db):
    for s in "abcd":
        add(db, s)
    first = pairs(run.propose(db, W1, WEEKS, FRI))
    second = pairs(run.propose(db, W1, WEEKS, FRI, reroll=True))
    assert first.isdisjoint(second)
    assert db.round(W1)["seed"] == 1


def test_biweekly_skips_a_week(db):
    for s in "abcd":
        add(db, s, freq="biweekly")
    run.propose(db, W1, WEEKS, FRI)
    run.send(db, W1)
    assert run.propose(db, W2, WEEKS, FRI + timedelta(days=7)) == []


def test_past_slots_not_booked(db):
    add(db, "a", pattern={(0, 0), (1, 0)})
    add(db, "b", pattern={(0, 0), (1, 0)})
    late = datetime(2026, 12, 7, 12, 0, tzinfo=TZ)  # Monday noon: Monday 09:00 has passed
    (c,) = run.propose(db, W1, WEEKS, late)
    assert datetime.fromisoformat(c["start"]).date() == date(2026, 12, 8)


def test_reschedule_options(db):
    add(db, "a", pattern={(0, 0), (1, 0), (1, 1), (2, 0)})
    add(db, "b", pattern={(0, 0), (1, 0), (1, 1), (2, 0)})
    run.propose(db, W1, WEEKS, FRI)
    (c,) = run.send(db, W1)[0]
    options = run.reschedule_options(db, c["id"], FRI)
    assert datetime.fromisoformat(c["start"]) not in options
    assert len(options) == 3


def test_reminders(db):
    add(db, "a", pattern={(0, 0)})
    add(db, "b", pattern={(0, 0)})
    run.propose(db, W1, WEEKS, FRI)
    (c,) = run.send(db, W1)[0]
    start = datetime.fromisoformat(c["start"])
    assert run.coffees_to_remind(db, start - timedelta(minutes=30)) == []
    assert [r["id"] for r in run.coffees_to_remind(db, start - timedelta(minutes=10))] == [c["id"]]
    db.update_coffee(c["id"], reminded=1)
    assert run.coffees_to_remind(db, start - timedelta(minutes=10)) == []
