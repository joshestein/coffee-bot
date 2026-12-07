"""SQLite storage. One short-lived connection per transaction (safe across the
Slack, scheduler and web threads)."""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterator

from coffee.schedule import TZ

PEOPLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    slack_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('fellow', 'rm', 'other')),
    rm_id TEXT,                          -- the fellow's RM (slack_id)
    joined INTEGER NOT NULL DEFAULT 0,
    paused INTEGER NOT NULL DEFAULT 0,
    frequency TEXT NOT NULL DEFAULT 'weekly',
    settings_updated_at TEXT
);
"""

SCHEMA = PEOPLE_SCHEMA + """
CREATE TABLE IF NOT EXISTS availability (
    slack_id TEXT NOT NULL,
    weekday INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    PRIMARY KEY (slack_id, weekday, slot)
);
CREATE TABLE IF NOT EXISTS away (
    slack_id TEXT NOT NULL,
    day TEXT NOT NULL,
    PRIMARY KEY (slack_id, day)
);
CREATE TABLE IF NOT EXISTS skip_weeks (week TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS rounds (
    week TEXT PRIMARY KEY,               -- Monday of the pairing week
    status TEXT NOT NULL CHECK (status IN ('proposed', 'sent')),
    seed INTEGER NOT NULL,
    shortfall TEXT NOT NULL DEFAULT '',  -- comma-separated ids who missed out
    revision INTEGER NOT NULL DEFAULT 1  -- +1 on every (re)proposal; admin buttons carry it
);
-- Per-person result of a sent round: whether they got all ('full'), some ('short')
-- or none ('none') of what they were due. Priority is derived from it (run.priorities).
CREATE TABLE IF NOT EXISTS round_people (
    week TEXT NOT NULL,
    slack_id TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('full', 'short', 'none')),
    notified INTEGER NOT NULL DEFAULT 0, -- 'none' only: the "no match" DM went out
    PRIMARY KEY (week, slack_id)
);
CREATE TABLE IF NOT EXISTS coffees (
    id INTEGER PRIMARY KEY,
    week TEXT NOT NULL,
    a TEXT NOT NULL,
    b TEXT NOT NULL,
    start TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('proposed', 'booked', 'cancelled')),
    channel TEXT,
    ts TEXT,
    reminded INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS coffees_week ON coffees (week);
"""


@dataclass(frozen=True)
class Coffee:
    id: int
    week: date
    a: str
    b: str
    start: datetime
    status: str
    channel: str | None = None
    ts: str | None = None
    reminded: bool = False

    def partner_of(self, user: str) -> str:
        if user == self.a:
            return self.b
        if user == self.b:
            return self.a
        raise ValueError(f"{user} isn't a participant in coffee {self.id}.")


def _coffee(row: sqlite3.Row) -> Coffee:
    return Coffee(
        id=row["id"],
        week=date.fromisoformat(row["week"]),
        a=row["a"],
        b=row["b"],
        start=datetime.fromisoformat(row["start"]),
        status=row["status"],
        channel=row["channel"],
        ts=row["ts"],
        reminded=bool(row["reminded"]),
    )


class DB:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with self.tx() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
            c.execute("BEGIN IMMEDIATE")
            people_sql = c.execute("SELECT sql FROM sqlite_master WHERE name = 'people'").fetchone()[0]
            if "role IN ('fellow', 'rm')" in people_sql:
                # SQLite requires rebuilding the table to widen its role constraint.
                c.execute("ALTER TABLE people RENAME TO people_old")
                c.execute(PEOPLE_SCHEMA)
                columns = "slack_id, name, email, role, rm_id, joined, paused, frequency, settings_updated_at"
                c.execute(f"INSERT INTO people ({columns}) SELECT {columns} FROM people_old")
                c.execute("DROP TABLE people_old")
            # Older installations could hold a preview to prevent automatic sending.
            c.execute("UPDATE rounds SET status = 'proposed' WHERE status = 'held'")

    @contextmanager
    def _use(self, c: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
        """`c` if given (to read or write inside a caller's transaction), else a new transaction."""
        if c:
            yield c
        else:
            with self.tx() as new:
                yield new

    @contextmanager
    def tx(self, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        """`immediate` takes the write lock before the first read, so a
        check-then-write inside the block can't interleave with another writer."""
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            with conn:  # commits, or rolls back on error
                if immediate:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()

    # People -----------------------------------------------------------------

    def upsert_person(self, slack_id: str, name: str, email: str, role: str, rm_id: str | None) -> None:
        with self.tx() as c:
            c.execute(
                """INSERT INTO people (slack_id, name, email, role, rm_id) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (slack_id) DO UPDATE SET
                     name = excluded.name, email = excluded.email,
                     role = excluded.role, rm_id = excluded.rm_id""",
                (slack_id, name, email, role, rm_id),
            )

    def person(self, slack_id: str) -> sqlite3.Row | None:
        with self.tx() as c:
            return c.execute("SELECT * FROM people WHERE slack_id = ?", (slack_id,)).fetchone()

    def people(self) -> list[sqlite3.Row]:
        with self.tx() as c:
            return c.execute("SELECT * FROM people ORDER BY name").fetchall()

    def update_person(self, slack_id: str, now: datetime, **fields) -> None:
        allowed = {"joined", "paused", "frequency"}
        assert fields and set(fields) <= allowed, fields
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self.tx() as c:
            c.execute(
                f"UPDATE people SET {cols}, settings_updated_at = ? WHERE slack_id = ?",
                (*fields.values(), now.isoformat(), slack_id),
            )

    # Availability -----------------------------------------------------------

    def availability(
        self, slack_id: str, c: sqlite3.Connection | None = None
    ) -> tuple[set[tuple[int, int]], set[date]]:
        with self._use(c) as c:
            pattern = {
                (r[0], r[1])
                for r in c.execute("SELECT weekday, slot FROM availability WHERE slack_id = ?", (slack_id,))
            }
            away = {date.fromisoformat(r[0]) for r in c.execute("SELECT day FROM away WHERE slack_id = ?", (slack_id,))}
        return pattern, away

    def set_availability(
        self,
        slack_id: str,
        pattern: set[tuple[int, int]],
        away: set[date],
        now: datetime,
        c: sqlite3.Connection | None = None,
    ) -> None:
        with self._use(c) as c:
            c.execute("DELETE FROM availability WHERE slack_id = ?", (slack_id,))
            c.execute("DELETE FROM away WHERE slack_id = ?", (slack_id,))
            c.executemany("INSERT INTO availability VALUES (?, ?, ?)", [(slack_id, d, s) for d, s in pattern])
            c.executemany("INSERT INTO away VALUES (?, ?)", [(slack_id, d.isoformat()) for d in away])
            c.execute("UPDATE people SET settings_updated_at = ? WHERE slack_id = ?", (now.isoformat(), slack_id))

    # Calendar ---------------------------------------------------------------

    def skip_weeks(self, c: sqlite3.Connection | None = None) -> set[date]:
        with self._use(c) as c:
            return {date.fromisoformat(r[0]) for r in c.execute("SELECT week FROM skip_weeks")}

    # Rounds and coffees -----------------------------------------------------

    def round(self, week: date, c: sqlite3.Connection | None = None) -> sqlite3.Row | None:
        with self._use(c) as c:
            return c.execute("SELECT * FROM rounds WHERE week = ?", (week.isoformat(),)).fetchone()

    def unnotified(self, week: date) -> list[str]:
        """People with no coffee in the sent round who haven't had the "no match" DM."""
        with self.tx() as c:
            return [
                r[0]
                for r in c.execute(
                    "SELECT slack_id FROM round_people WHERE week = ? AND outcome = 'none' AND notified = 0",
                    (week.isoformat(),),
                )
            ]

    def outcomes(self, before: date) -> list[sqlite3.Row]:
        """round_people rows for rounds before `before`, newest first."""
        with self.tx() as c:
            return c.execute(
                "SELECT * FROM round_people WHERE week < ? ORDER BY week DESC", (before.isoformat(),)
            ).fetchall()

    def mark_notified(self, week: date, slack_id: str) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE round_people SET notified = 1 WHERE week = ? AND slack_id = ?", (week.isoformat(), slack_id)
            )

    def coffee(self, coffee_id: int, c: sqlite3.Connection | None = None) -> Coffee | None:
        with self._use(c) as c:
            row = c.execute("SELECT * FROM coffees WHERE id = ?", (coffee_id,)).fetchone()
            return _coffee(row) if row else None

    def coffees(
        self, week: date | None = None, status: str | None = None, c: sqlite3.Connection | None = None
    ) -> list[Coffee]:
        sql, args = "SELECT * FROM coffees WHERE 1=1", []
        if week:
            sql, args = sql + " AND week = ?", [*args, week.isoformat()]
        if status:
            sql, args = sql + " AND status = ?", [*args, status]
        with self._use(c) as c:
            return [_coffee(row) for row in c.execute(sql + " ORDER BY start, id", args)]

    def upcoming_coffees(self, user: str, now: datetime, c: sqlite3.Connection | None = None) -> list[Coffee]:
        with self._use(c) as c:
            rows = c.execute(
                """SELECT * FROM coffees WHERE status = 'booked' AND (a = ? OR b = ?)
                   AND start > ? ORDER BY start, id""",
                (user, user, now.astimezone(TZ).isoformat()),
            )
            return [_coffee(row) for row in rows]

    def update_coffee(self, coffee_id: int, c: sqlite3.Connection | None = None, **fields) -> None:
        allowed = {"status", "start", "channel", "ts", "reminded"}
        assert fields and set(fields) <= allowed, fields
        cols = ", ".join(f"{k} = ?" for k in fields)
        with self._use(c) as c:
            c.execute(f"UPDATE coffees SET {cols} WHERE id = ?", (*fields.values(), coffee_id))
