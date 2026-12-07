"""Load the roster: `python -m coffee.roster roster.csv` (columns: name,email,role,rm_email)."""

from __future__ import annotations

import csv
import os
import sys

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from coffee.config import DEFAULT_DB_PATH
from coffee.db import DB


def lookup(client: WebClient, email: str) -> dict | None:
    try:
        return client.users_lookupByEmail(email=email)["user"]
    except SlackApiError:
        return None


def add_person(client: WebClient, db: DB, email: str, role: str, rm_email: str | None, name: str = "") -> str:
    if role not in ("fellow", "rm", "other"):
        return f"Unknown role {role!r}. Use fellow, rm, or other."
    user = lookup(client, email)
    if not user:
        return f"No Slack user with email {email}."
    rm_id = None
    if rm_email:
        rm = lookup(client, rm_email)
        if not rm:
            return f"No Slack user with email {rm_email} (the RM)."
        rm_id = rm["id"]
    db.upsert_person(user["id"], name or user.get("real_name") or user["name"], email, role, rm_id)
    return f"Added <@{user['id']}> as {role}."


def main(path: str) -> None:
    client = WebClient(token=os.environ["SLACK_BOT_TOKEN"])
    db = DB(os.environ.get("DB_PATH", DEFAULT_DB_PATH))
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    # RMs first, so fellows' RMs resolve.
    for row in sorted(rows, key=lambda r: r["role"] != "rm"):
        msg = add_person(
            client,
            db,
            row["email"].strip(),
            row["role"].strip(),
            row.get("rm_email", "").strip() or None,
            row["name"].strip(),
        )
        print(f"{row['email']}: {msg}")


if __name__ == "__main__":
    main(sys.argv[1])
