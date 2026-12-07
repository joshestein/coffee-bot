import sqlite3
from unittest.mock import Mock

from coffee.db import DB, PEOPLE_SCHEMA
from coffee.roster import add_person


def test_add_office_participant_to_existing_roster(tmp_path):
    path = str(tmp_path / "roster.db")
    fellow = ("F", "Fellow", "f@office.org", "fellow", "R", 1, 0, "monthly", "2026-12-07")
    with sqlite3.connect(path) as conn:
        conn.execute(PEOPLE_SCHEMA.replace(", 'other'", ""))
        conn.execute("INSERT INTO people VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", fellow)
    db = DB(path)
    client = Mock()
    client.users_lookupByEmail.return_value = {"user": {"id": "D", "real_name": "Director"}}
    assert add_person(client, db, "d@office.org", "other", None) == "Added <@D> as other."
    reopened = DB(path)
    assert tuple(reopened.person("F")) == fellow
    director = reopened.person("D")
    assert (director["role"], director["rm_id"], director["joined"]) == ("other", None, 0)
