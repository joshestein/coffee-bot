"""The weekly round and coffee changes: DB in, DB out. No Slack here."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from coffee.config import Config
from coffee.db import DB
from coffee.matching import Person, WeekInput, match_week, pair_key
from coffee.schedule import SLOT_MINUTES, coffees_due, pairing_weeks, week_slots, weeks_between


def weeks(cfg: Config, db: DB) -> list[date]:
    return pairing_weeks(cfg.first_week, cfg.last_week, set(cfg.skip_weeks) | db.skip_weeks())


def build_week(db: DB, week: date, all_weeks: list[date], now: datetime, reroll_pairs=frozenset()) -> WeekInput:
    """Everything the matcher needs for `week`, from the DB."""
    booked = db.coffees(status="booked")
    last: dict[str, datetime] = {}
    met: dict = {}
    for c in booked:
        start = datetime.fromisoformat(c["start"])
        if date.fromisoformat(c["week"]) >= week:
            continue  # only history before this week
        for pid in (c["a"], c["b"]):
            last[pid] = max(last.get(pid, start), start)
        ago = weeks_between(start, week, all_weeks)
        key = pair_key(c["a"], c["b"])
        met[key] = min(met.get(key, ago), ago)
    for key in reroll_pairs:
        met[key] = 0  # last proposal's pairs count as repeats from 0 weeks ago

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
        people.append(Person(p["slack_id"], p["role"], due, free, p["priority"]))
    return WeekInput(people, forbidden, met)


def propose(db: DB, week: date, all_weeks: list[date], now: datetime, reroll: bool = False) -> list:
    """(Re)compute the proposal for `week`. Returns the proposed coffee rows."""
    existing = db.round(week)
    if existing and existing["status"] == "sent":
        raise ValueError(f"round {week} already sent")
    seed = existing["seed"] + 1 if existing and reroll else 0
    old = db.coffees(week, "proposed") if reroll else []
    week_input = build_week(db, week, all_weeks, now, frozenset(pair_key(c["a"], c["b"]) for c in old))
    result = match_week(week_input, seed=seed)

    with db.tx() as c:
        c.execute("DELETE FROM coffees WHERE week = ? AND status = 'proposed'", (week.isoformat(),))
        c.executemany(
            "INSERT INTO coffees (week, a, b, start, status) VALUES (?, ?, ?, ?, 'proposed')",
            [(week.isoformat(), m.a, m.b, m.start.isoformat()) for m in result.matches],
        )
        c.execute(
            """INSERT INTO rounds (week, status, seed, shortfall) VALUES (?, 'proposed', ?, ?)
               ON CONFLICT (week) DO UPDATE SET status = 'proposed', seed = excluded.seed,
                 shortfall = excluded.shortfall""",
            (week.isoformat(), seed, ",".join(sorted(result.shortfall))),
        )
    return db.coffees(week, "proposed")


def send(db: DB, week: date) -> tuple[list, list[str]]:
    """Book the proposal and update priorities. Returns (booked coffees, ids who missed out)."""
    rnd = db.round(week)
    if not rnd or rnd["status"] == "sent":
        raise ValueError(f"no unsent round for {week}")
    missed = [s for s in rnd["shortfall"].split(",") if s]
    got_all = {pid for c in db.coffees(week, "proposed") for pid in (c["a"], c["b"])} - set(missed)
    with db.tx() as c:
        c.execute("UPDATE coffees SET status = 'booked' WHERE week = ? AND status = 'proposed'", (week.isoformat(),))
        c.execute("UPDATE rounds SET status = 'sent' WHERE week = ?", (week.isoformat(),))
        c.executemany("UPDATE people SET priority = priority + 1 WHERE slack_id = ?", [(p,) for p in missed])
        c.executemany("UPDATE people SET priority = 0 WHERE slack_id = ?", [(p,) for p in got_all])
    return db.coffees(week, "booked"), missed


def reschedule_options(db: DB, coffee_id: int, now: datetime, limit: int = 3) -> list[datetime]:
    """Next slots this week both people are free, on days neither has another coffee."""
    coffee = db.coffee(coffee_id)
    week = date.fromisoformat(coffee["week"])
    current = datetime.fromisoformat(coffee["start"])
    free = None
    busy_days = set()
    for pid in (coffee["a"], coffee["b"]):
        pattern, away = db.availability(pid)
        slots = week_slots(week, pattern, away)
        free = slots if free is None else free & slots
    for c in db.coffees(week, "booked"):
        if c["id"] != coffee_id and {c["a"], c["b"]} & {coffee["a"], coffee["b"]}:
            busy_days.add(datetime.fromisoformat(c["start"]).date())
    options = sorted(s for s in free if s > now and s != current and s.date() not in busy_days)
    return options[:limit]


def coffees_to_remind(db: DB, now: datetime, minutes: int = 15) -> list:
    soon = now + timedelta(minutes=minutes)
    return [
        c for c in db.coffees(status="booked")
        if not c["reminded"] and now < datetime.fromisoformat(c["start"]) <= soon
    ]


def coffee_end(start: datetime) -> datetime:
    return start + timedelta(minutes=SLOT_MINUTES)

