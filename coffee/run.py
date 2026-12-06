"""The weekly round and coffee changes: DB in, DB out. No Slack here."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import NamedTuple

from coffee.config import Config
from coffee.db import DB, Coffee
from coffee.matching import Person, WeekInput, WeekResult, match_week, pair_key
from coffee.schedule import SLOT_MINUTES, TZ, coffees_due, pairing_weeks, week_slots, weeks_between


class RoundError(ValueError):
    """A round change that can't happen. The message is shown to the admin."""


class Proposal(NamedTuple):
    revision: int
    held: bool
    coffees: list[Coffee]
    missed: list[str]  # due more coffees than proposed (some may still have one)


def weeks(cfg: Config, db: DB, c: sqlite3.Connection | None = None) -> list[date]:
    return pairing_weeks(cfg.first_week, cfg.last_week, set(cfg.skip_weeks) | db.skip_weeks(c))


def _require_pairing_week(db: DB, cfg: Config, week: date, c: sqlite3.Connection) -> list[date]:
    calendar = weeks(cfg, db, c)
    if week not in calendar:
        raise RoundError(f"{week} isn't a pairing week.")
    return calendar


def skip(db: DB, week: date) -> None:
    with db.tx(immediate=True) as c:
        rnd = db.round(week, c)
        if rnd and rnd["status"] == "sent":
            raise RoundError(f"The round for {week} was already sent. Cancel its coffees instead.")
        c.execute("INSERT OR IGNORE INTO skip_weeks VALUES (?)", (week.isoformat(),))


def outcomes(coffees, missed) -> dict[str, str]:
    """Per person in a round: 'full' (got all they were due), 'short' (some) or 'none'."""
    matched = {pid for c in coffees for pid in (c.a, c.b)}
    return {pid: "full" for pid in matched} | {pid: "short" if pid in matched else "none" for pid in missed}


def priorities(db: DB, week: date) -> dict[str, int]:
    """Priority before `week` (CONTEXT.md): sent rounds in a row, newest first, where someone missed out.

    Rounds they weren't due in have no row, and a 'full' round with a cancelled coffee is
    skipped too, so neither raises nor resets it.
    """
    cancelled = {(c.week, pid) for c in db.coffees(status="cancelled") for pid in (c.a, c.b)}
    out: dict[str, int] = {}
    done: set[str] = set()
    for r in db.outcomes(week):
        pid = r["slack_id"]
        if pid in done or (r["outcome"] == "full" and (date.fromisoformat(r["week"]), pid) in cancelled):
            continue
        if r["outcome"] == "full":
            done.add(pid)
        else:
            out[pid] = out.get(pid, 0) + 1
    return out


def build_week(db: DB, week: date, all_weeks: list[date], now: datetime, reroll_pairs=frozenset()) -> WeekInput:
    """Everything the matcher needs for `week`, from the DB."""
    booked = db.coffees(status="booked")
    last: dict[str, datetime] = {}
    met: dict = {}
    for c in booked:
        start = c.start
        if c.week >= week:
            continue  # only history before this week
        for pid in (c.a, c.b):
            last[pid] = max(last.get(pid, start), start)
        ago = weeks_between(start, week, all_weeks)
        key = pair_key(c.a, c.b)
        met[key] = min(met.get(key, ago), ago)
    for key in reroll_pairs:
        met[key] = 0  # last proposal's pairs count as repeats from 0 weeks ago

    priority = priorities(db, week)
    people, forbidden = [], set()
    for p in db.people():
        if p["rm_id"]:
            forbidden.add(pair_key(p["slack_id"], p["rm_id"]))
        if not p["joined"] or p["paused"]:
            continue
        pattern, away = db.availability(p["slack_id"])
        free = frozenset(s for s in week_slots(week, pattern, away) if s > now)
        since = weeks_between(last[p["slack_id"]], week, all_weeks) if p["slack_id"] in last else None
        due = coffees_due(p["frequency"], since)
        people.append(Person(p["slack_id"], p["role"], due, free, priority.get(p["slack_id"], 0)))
    return WeekInput(people, forbidden, met)


def _revision(rnd: sqlite3.Row | None) -> int | None:
    return rnd["revision"] if rnd else None


def _check_revision(rnd: sqlite3.Row, revision: int | None) -> None:
    if revision is not None and rnd["revision"] != revision:
        raise RoundError("That preview is out of date. Use the latest one.")


def _unsent_round(
    db: DB, c: sqlite3.Connection, week: date, statuses: tuple[str, ...], revision: int | None
) -> sqlite3.Row:
    """The round for `week`, if its status is one of `statuses` and it's at `revision` (if given)."""
    rnd = db.round(week, c)
    if not rnd or rnd["status"] not in statuses:
        raise RoundError(
            f"No {' or '.join(statuses)} round for {week}"
            + (f" (it's {rnd['status']})." if rnd else ". Preview it first.")
        )
    _check_revision(rnd, revision)
    return rnd


def _proposal(db: DB, c: sqlite3.Connection, week: date, rnd: sqlite3.Row) -> Proposal:
    return Proposal(
        rnd["revision"],
        rnd["status"] == "held",
        db.coffees(week, "proposed", c),
        rnd["shortfall"].split(",") if rnd["shortfall"] else [],
    )


class _MatchRequest(NamedTuple):
    inputs: WeekInput
    seed: int
    previous_revision: int | None


def _prepare_proposal(db: DB, cfg: Config, week: date, reroll: bool, revision: int | None) -> Proposal | _MatchRequest:
    with db.tx() as c:
        c.execute("BEGIN")  # Read the revision and its coffees from the same snapshot.
        calendar = _require_pairing_week(db, cfg, week, c)
        existing = db.round(week, c)
        if existing and existing["status"] == "sent":
            raise RoundError(f"The round for {week} was already sent.")
        old = []
        seed = 0
        if existing:
            _check_revision(existing, revision)
            previous = _proposal(db, c, week, existing)
            if not reroll:
                return previous
            seed = existing["seed"] + 1
            old = previous.coffees

    week_input = build_week(db, week, calendar, cfg.now(), frozenset(pair_key(c.a, c.b) for c in old))
    return _MatchRequest(week_input, seed, _revision(existing))


def _save_proposal(
    db: DB, cfg: Config, week: date, request: _MatchRequest, result: WeekResult, reroll: bool
) -> Proposal:
    w = week.isoformat()
    with db.tx(immediate=True) as c:
        _require_pairing_week(db, cfg, week, c)
        current = db.round(week, c)
        if current and current["status"] == "sent":
            raise RoundError(f"The round for {week} was sent while matching.")
        if current and not reroll:
            return _proposal(db, c, week, current)
        if _revision(current) != request.previous_revision:
            raise RoundError(f"The round for {week} changed while matching. Try again.")
        c.execute("DELETE FROM coffees WHERE week = ? AND status = 'proposed'", (w,))
        c.executemany(
            "INSERT INTO coffees (week, a, b, start, status) VALUES (?, ?, ?, ?, 'proposed')",
            [(w, m.a, m.b, m.start.isoformat()) for m in result.matches],
        )
        rnd = c.execute(
            """INSERT INTO rounds (week, status, seed, shortfall) VALUES (?, 'proposed', ?, ?)
               ON CONFLICT (week) DO UPDATE SET seed = excluded.seed, shortfall = excluded.shortfall,
                 revision = rounds.revision + 1
               RETURNING *""",
            (w, request.seed, ",".join(sorted(result.shortfall))),
        ).fetchone()
        return _proposal(db, c, week, rnd)


def propose(db: DB, cfg: Config, week: date, reroll: bool = False, revision: int | None = None) -> Proposal:
    """Show the saved proposal, creating it on first preview. Only a reroll replaces it."""
    prepared = _prepare_proposal(db, cfg, week, reroll, revision)
    if isinstance(prepared, Proposal):
        return prepared
    result = match_week(prepared.inputs, seed=prepared.seed)
    return _save_proposal(db, cfg, week, prepared, result, reroll)


def hold(db: DB, cfg: Config, week: date, revision: int | None = None) -> None:
    with db.tx(immediate=True) as c:
        _require_pairing_week(db, cfg, week, c)
        _unsent_round(db, c, week, ("proposed",), revision)
        c.execute("UPDATE rounds SET status = 'held' WHERE week = ?", (week.isoformat(),))


def send(db: DB, cfg: Config, week: date, revision: int | None = None, include_held: bool = True) -> list[Coffee]:
    """Book the proposal and record who missed out, once. Returns the booked coffees.

    Keep valid previewed coffees in time order, up to each person's current frequency.
    Record outcomes against the current due counts in the same booking transaction.
    """
    w = week.isoformat()
    with db.tx(immediate=True) as c:
        calendar = _require_pairing_week(db, cfg, week, c)
        _unsent_round(db, c, week, ("proposed", "held") if include_held else ("proposed",), revision)
        proposed = db.coffees(week, "proposed", c)
        now = cfg.now()
        if any(p.start <= now for p in proposed):
            raise RoundError(
                f"Some proposed slots for {week} have passed. Run `/coffee admin reroll` for a fresh proposal."
            )
        current = build_week(db, week, calendar, now)
        people = {p.id: p for p in current.people}
        remaining = {p.id: p.due for p in current.people}
        booked = []
        for coffee in proposed:
            pair = (coffee.a, coffee.b)
            if pair_key(*pair) in current.forbidden or any(
                remaining.get(pid, 0) == 0 or coffee.start not in people[pid].free for pid in pair
            ):
                c.execute("DELETE FROM coffees WHERE id = ?", (coffee.id,))
                continue
            booked.append(coffee)
            for pid in pair:
                remaining[pid] -= 1

        missed = [pid for pid, count in remaining.items() if count > 0]
        c.executemany(
            "INSERT INTO round_people (week, slack_id, outcome) VALUES (?, ?, ?)",
            [(w, pid, o) for pid, o in outcomes(booked, missed).items()],
        )
        c.execute("UPDATE coffees SET status = 'booked' WHERE week = ? AND status = 'proposed'", (w,))
        c.execute("UPDATE rounds SET status = 'sent' WHERE week = ?", (w,))
        return db.coffees(week, "booked", c)


def cancel(db: DB, coffee_id: int) -> Coffee | None:
    """Cancel a booked coffee. Returns it, or None if it wasn't booked.

    Priority-neutral by construction: `priorities` skips rounds with a cancelled coffee.
    """
    with db.tx(immediate=True) as c:
        coffee = db.coffee(coffee_id, c)
        if not coffee or coffee.status != "booked":
            return None
        db.update_coffee(coffee_id, c, status="cancelled")
        return db.coffee(coffee_id, c)


def reschedule(db: DB, coffee_id: int, start: datetime, now: datetime) -> Coffee | None:
    """Move a booked coffee to `start` if that's still free. Returns it, or None."""
    with db.tx(immediate=True) as c:
        coffee = db.coffee(coffee_id, c)
        if not coffee or coffee.status != "booked" or start not in reschedule_options(db, coffee_id, now, None, c):
            return None
        db.update_coffee(coffee_id, c, start=start.astimezone(TZ).isoformat(), reminded=0)
        return db.coffee(coffee_id, c)


def reschedule_options(
    db: DB, coffee_id: int, now: datetime, limit: int | None = 3, c: sqlite3.Connection | None = None
) -> list[datetime]:
    """Next slots this week both people are free, on days neither has another coffee."""
    coffee = db.coffee(coffee_id, c)
    week = coffee.week
    current = coffee.start
    free = None
    busy_days = set()
    for pid in (coffee.a, coffee.b):
        pattern, away = db.availability(pid, c)
        slots = week_slots(week, pattern, away)
        free = slots if free is None else free & slots
    for other in db.coffees(week, "booked", c):
        if other.id != coffee_id and {other.a, other.b} & {coffee.a, coffee.b}:
            busy_days.add(other.start.date())
    options = sorted(s for s in free if s > now and s != current and s.date() not in busy_days)
    return options[:limit]


def set_availability(
    db: DB, user: str, pattern: set[tuple[int, int]], away: set[date], confirmed: Collection[int], now: datetime
) -> list[Coffee]:
    """Save new availability and cancel the booked coffees it clashes with, in one transaction.

    Returns the clashing coffees. Saves and cancels nothing unless all are in `confirmed`.
    """
    with db.tx(immediate=True) as c:
        clashing = [x for x in db.upcoming_coffees(user, now, c) if x.start not in week_slots(x.week, pattern, away)]
        if any(x.id not in confirmed for x in clashing):
            return clashing
        db.set_availability(user, pattern, away, now, c)
        for x in clashing:
            db.update_coffee(x.id, c, status="cancelled")
        return [replace(x, status="cancelled") for x in clashing]


def coffees_to_remind(db: DB, now: datetime, minutes: int = 15) -> list[Coffee]:
    soon = now + timedelta(minutes=minutes)
    return [c for c in db.coffees(status="booked") if c.channel and not c.reminded and now < c.start <= soon]


def coffee_end(start: datetime) -> datetime:
    return start + timedelta(minutes=SLOT_MINUTES)
