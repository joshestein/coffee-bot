"""SQLite backups: `python -m coffee.backup [label]` (deploy.sh), and daily from main.py."""

from __future__ import annotations

import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from coffee.config import DEFAULT_DB_PATH
from coffee.schedule import TZ

KEEP = 14  # per label


def backup(db_path: str, label: str = "daily", keep: int = KEEP) -> Path | None:
    """Copy the DB to backups/<label>-<timestamp>.db next to it, keeping the newest `keep`."""
    if not os.path.exists(db_path):
        return None
    folder = Path(db_path).parent / "backups"
    folder.mkdir(exist_ok=True)
    dest = folder / f"{label}-{datetime.now(TZ):%Y%m%d-%H%M%S}.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("VACUUM INTO ?", (str(dest),))  # consistent copy, safe while the bot runs
    for old in sorted(folder.glob(f"{label}-*.db"))[:-keep]:
        old.unlink()
    return dest


if __name__ == "__main__":
    print(backup(os.environ.get("DB_PATH", DEFAULT_DB_PATH), *sys.argv[1:2]) or "No DB yet: nothing to back up.")
