from datetime import date, datetime, timedelta
from itertools import product

import pytest

from coffee import run
from coffee.config import Config
from coffee.run import RoundError
from coffee.schedule import SLOTS_PER_DAY, TZ, WEEKDAYS, pairing_weeks

WEEKS = pairing_weeks(date(2026, 12, 7), date(2027, 2, 8), {date(2026, 12, 21), date(2026, 12, 28)})
W1, W2, W3 = WEEKS[:3]
FRI = datetime(2026, 12, 4, 10, 0, tzinfo=TZ)
ALL = set(product(WEEKDAYS, range(SLOTS_PER_DAY)))


def config(now=FRI):
    return Config(
        "xoxb",
        "xapp",
        "secret",
        "https://coffee.test",
        ":memory:",
        frozenset({"admin"}),
        W1,
        WEEKS[-1],
        frozenset({date(2026, 12, 21), date(2026, 12, 28)}),
        fixed_now=now,
    )


def add(db, sid, role="fellow", rm=None, pattern=ALL, freq="weekly", joined=True):
    db.upsert_person(sid, sid.upper(), f"{sid}@x.org", role, rm)
    db.set_availability(sid, pattern, set(), FRI)
    db.update_person(sid, FRI, joined=int(joined), frequency=freq)


def pairs(coffees):
    return {frozenset((c.a, c.b)) for c in coffees}


def test_propose_and_send(db):
    for s in "abcd":
        add(db, s)
    p = run.propose(db, config(), W1)
    assert len(p.coffees) == 2 and p.missed == []
    assert len(run.send(db, config(), W1)) == 2
    assert db.round(W1)["status"] == "sent"
    with pytest.raises(RoundError):
        run.propose(db, config(), W1)
    with pytest.raises(RoundError):  # only once
        run.send(db, config(), W1)


def test_rm_not_matched_with_own_fellow(db):
    add(db, "rm", role="rm")
    add(db, "f", rm="rm")
    assert run.propose(db, config(), W1).coffees == []


def test_unjoined_and_paused_excluded(db):
    add(db, "a")
    add(db, "b", joined=False)
    add(db, "c")
    db.update_person("c", FRI, paused=1)
    assert run.propose(db, config(), W1).coffees == []


def test_missed_out_raises_priority_and_resets(db):
    for s in "abc":
        add(db, s)
    (missed,) = run.propose(db, config(), W1).missed
    run.send(db, config(), W1)
    assert run.priorities(db, W2) == {missed: 1}
    # Next week the person who missed out is matched first, and their priority resets.
    run.propose(db, config(FRI + timedelta(days=7)), W2)
    run.send(db, config(FRI + timedelta(days=7)), W2)
    assert run.priorities(db, W3).get(missed, 0) == 0


def test_history_avoids_repeats(db):
    for s in "abcd":
        add(db, s)
    run.propose(db, config(), W1)
    run.send(db, config(), W1)
    first = pairs(db.coffees(W1, "booked"))
    run.propose(db, config(FRI + timedelta(days=7)), W2)
    assert pairs(db.coffees(W2, "proposed")).isdisjoint(first)


def test_reroll_avoids_last_proposal(db):
    for s in "abcd":
        add(db, s)
    first = run.propose(db, config(), W1)
    second = run.propose(db, config(), W1, reroll=True)
    assert pairs(first.coffees).isdisjoint(pairs(second.coffees))
    assert db.round(W1)["seed"] == 1
    assert second.revision == first.revision + 1


def test_biweekly_skips_a_week(db):
    for s in "abcd":
        add(db, s, freq="biweekly")
    run.propose(db, config(), W1)
    run.send(db, config(), W1)
    assert run.propose(db, config(FRI + timedelta(days=7)), W2).coffees == []


def test_past_slots_not_booked(db):
    add(db, "a", pattern={(0, 0), (1, 0)})
    add(db, "b", pattern={(0, 0), (1, 0)})
    late = datetime(2026, 12, 7, 12, 0, tzinfo=TZ)  # Monday noon: Monday 09:00 has passed
    (c,) = run.propose(db, config(late), W1).coffees
    assert c.start.date() == date(2026, 12, 8)


def test_upcoming_coffees_for_each_participant(db):
    for sid in "abcd":
        add(db, sid)
    run.propose(db, config(), W1)
    assert db.upcoming_coffees("a", FRI) == []

    for coffee in run.send(db, config(), W1):
        for user, partner in ((coffee.a, coffee.b), (coffee.b, coffee.a)):
            (upcoming,) = db.upcoming_coffees(user, FRI)
            assert upcoming == coffee and upcoming.partner_of(user) == partner
            assert db.upcoming_coffees(user, coffee.start) == []
        run.cancel(db, coffee.id)
        assert db.upcoming_coffees(coffee.a, FRI) == []


def test_reschedule_options(db):
    add(db, "a", pattern={(0, 0), (1, 0), (1, 1), (2, 0)})
    add(db, "b", pattern={(0, 0), (1, 0), (1, 1), (2, 0)})
    run.propose(db, config(), W1)
    (c,) = run.send(db, config(), W1)
    options = run.reschedule_options(db, c.id, FRI)
    assert c.start not in options
    assert len(options) == 3


def test_reminders(db):
    add(db, "a", pattern={(0, 0)})
    add(db, "b", pattern={(0, 0)})
    run.propose(db, config(), W1)
    (c,) = run.send(db, config(), W1)
    start = c.start
    assert run.coffees_to_remind(db, start - timedelta(minutes=10)) == []  # not delivered yet
    db.update_coffee(c.id, channel="G1", ts="1")
    assert run.coffees_to_remind(db, start - timedelta(minutes=30)) == []
    assert [r.id for r in run.coffees_to_remind(db, start - timedelta(minutes=10))] == [c.id]
    db.update_coffee(c.id, reminded=1)
    assert run.coffees_to_remind(db, start - timedelta(minutes=10)) == []


def test_stale_revision_rejected(db):
    for s in "abcd":
        add(db, s)
    first = run.propose(db, config(), W1)
    latest = run.propose(db, config(), W1, reroll=True)
    for stale in (
        lambda: run.send(db, config(), W1, first.revision),
        lambda: run.hold(db, config(), W1, first.revision),
        lambda: run.propose(db, config(), W1, reroll=True, revision=first.revision),
    ):
        with pytest.raises(RoundError, match="out of date"):
            stale()
    assert pairs(run.send(db, config(), W1, latest.revision)) == pairs(latest.coffees)


def test_round_sent_while_matching(db, monkeypatch):
    for s in "abcd":
        add(db, s)
    run.propose(db, config(), W1)
    real = run.match_week

    def send_meanwhile(*args, **kw):
        run.send(db, config(), W1)  # e.g. the noon send lands mid-reroll
        return real(*args, **kw)

    monkeypatch.setattr(run, "match_week", send_meanwhile)
    with pytest.raises(RoundError, match="sent while matching"):
        run.propose(db, config(), W1, reroll=True)
    assert len(db.coffees(W1, "booked")) == 2 and db.coffees(W1, "proposed") == []


def test_hold(db):
    for s in "ab":
        add(db, s)
    with pytest.raises(RoundError, match="Preview it first"):
        run.hold(db, config(), W1)
    run.propose(db, config(), W1)
    run.hold(db, config(), W1)
    with pytest.raises(RoundError):  # already held
        run.hold(db, config(), W1)
    assert run.propose(db, config(), W1, reroll=True).held  # re-roll keeps it held
    with pytest.raises(RoundError):  # the scheduled send skips held rounds
        run.send(db, config(), W1, include_held=False)
    run.send(db, config(), W1)
    with pytest.raises(RoundError):  # can't hold a sent round
        run.hold(db, config(), W1)


def test_send_rejects_passed_slots(db):
    add(db, "a", pattern={(0, 0)})
    add(db, "b", pattern={(0, 0)})
    run.propose(db, config(), W1)
    with pytest.raises(RoundError, match="passed"):
        run.send(db, config(datetime(2026, 12, 7, 12, 0, tzinfo=TZ)), W1)


def test_send_drops_coffees_at_slots_no_longer_free(db):
    for s in "abcd":
        add(db, s, pattern={(0, 0)})
    p = run.propose(db, config(), W1)
    gone = p.coffees[0]
    db.set_availability(gone.a, set(), set(), FRI)  # after the preview, before the send
    booked = run.send(db, config(), W1)
    assert pairs(booked) == pairs(p.coffees[1:])
    assert db.coffee(gone.id) is None
    assert set(db.unnotified(W1)) == {gone.a, gone.b}  # missed out: priority and a no-match DM
    assert run.priorities(db, W2) == {gone.a: 1, gone.b: 1}


def test_set_availability_saves_nothing_until_clashes_confirmed(db):
    add(db, "a", pattern={(0, 0)})
    add(db, "b", pattern={(0, 0)})
    run.propose(db, config(), W1)
    (c,) = run.send(db, config(), W1)
    assert run.set_availability(db, "a", {(1, 0)}, set(), [], FRI) == [c]
    assert db.availability("a")[0] == {(0, 0)} and db.coffee(c.id).status == "booked"
    (cancelled,) = run.set_availability(db, "a", {(1, 0)}, set(), [c.id], FRI)
    assert cancelled.status == "cancelled" == db.coffee(c.id).status
    assert db.availability("a")[0] == {(1, 0)}


def test_cancel_is_neutral_for_priority(db):
    for s in "abc":
        add(db, s)
    (missed,) = run.propose(db, config(), W1).missed
    run.send(db, config(), W1)
    fri2 = FRI + timedelta(days=7)
    run.propose(db, config(fri2), W2)
    booked = run.send(db, config(fri2), W2)
    assert run.priorities(db, W3).get(missed, 0) == 0
    # Cancelled after the next round already ran (a Friday-afternoon coffee): still neutral.
    run.propose(db, config(fri2), W3)
    run.send(db, config(fri2), W3)
    (theirs,) = [c for c in booked if missed in (c.a, c.b)]
    assert run.cancel(db, theirs.id).status == "cancelled"
    assert run.priorities(db, W3)[missed] == 1  # their turn isn't lost
    assert run.cancel(db, theirs.id) is None


def test_partial_shortfall(db):
    add(db, "a", freq="twice_weekly")
    add(db, "b")
    p = run.propose(db, config(), W1)
    assert p.missed == ["a"] and len(p.coffees) == 1
    run.send(db, config(), W1)
    assert run.priorities(db, W2) == {"a": 1}
    assert db.unnotified(W1) == []  # a got a coffee, so no "no match" DM


def test_reschedule_rechecks(db):
    add(db, "a", pattern={(0, 0), (1, 0)})
    add(db, "b", pattern={(0, 0), (1, 0)})
    run.propose(db, config(), W1)
    (c,) = run.send(db, config(), W1)
    (option,) = run.reschedule_options(db, c.id, FRI)
    assert not run.reschedule(db, c.id, option + timedelta(hours=1), FRI)
    assert run.reschedule(db, c.id, option, FRI)
    assert db.coffee(c.id).start == option


def test_preview_reuses_saved_proposal(db, monkeypatch):
    for sid in "abc":
        add(db, sid)
    cfg = config()
    original = run.propose(db, cfg, W1)
    run.hold(db, cfg, W1)
    monkeypatch.setattr(run, "match_week", lambda *a, **kw: pytest.fail("preview reran the matcher"))
    assert run.propose(db, cfg, W1) == original._replace(held=True)
    assert len(run.send(db, cfg, W1, original.revision)) == 1


def test_skipped_week_rejects_saved_preview_controls(db):
    cfg = config()
    proposal = run.propose(db, cfg, W1)
    run.skip(db, W1)
    for action in (
        lambda: run.send(db, cfg, W1, proposal.revision),
        lambda: run.hold(db, cfg, W1, proposal.revision),
        lambda: run.propose(db, cfg, W1, reroll=True, revision=proposal.revision),
    ):
        with pytest.raises(RoundError, match="isn't a pairing week"):
            action()
    assert db.round(W1)["status"] == "proposed"


def test_skip_during_matching_prevents_new_proposal(db, monkeypatch):
    match = run.match_week

    def skip_then_match(*args, **kwargs):
        run.skip(db, W1)
        return match(*args, **kwargs)

    monkeypatch.setattr(run, "match_week", skip_then_match)
    with pytest.raises(RoundError, match="isn't a pairing week"):
        run.propose(db, config(), W1)
    assert db.round(W1) is None


def test_pause_after_preview_updates_bookings_and_shortfalls(db):
    for sid in "abc":
        add(db, sid)
    preview = run.propose(db, config(), W1)
    (coffee,) = preview.coffees
    for sid in [coffee.a, *preview.missed]:
        db.update_person(sid, FRI, paused=1)
    assert run.send(db, config(), W1) == []
    assert db.unnotified(W1) == [coffee.b]
    assert run.priorities(db, W2) == {coffee.b: 1}


def test_lower_frequency_keeps_first_previewed_coffee(db):
    add(db, "a", freq="twice_weekly")
    for sid in "bc":
        add(db, sid)
    first, second = run.propose(db, config(), W1).coffees
    db.update_person("a", FRI, frequency="weekly")
    assert [c.id for c in run.send(db, config(), W1)] == [first.id]
    assert run.priorities(db, W2) == {second.partner_of("a"): 1}


def test_frequency_change_uses_previous_bookings(db):
    for sid in "ab":
        add(db, sid)
    run.propose(db, config(), W1)
    run.send(db, config(), W1)
    assert run.propose(db, config(), W2).coffees
    db.update_person("a", FRI, frequency="biweekly")
    assert run.send(db, config(), W2) == []
    assert db.unnotified(W2) == ["b"]
