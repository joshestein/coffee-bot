"""Settings: secrets and deployment from environment variables, the fellowship calendar in code."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime

from coffee.schedule import TZ


DEFAULT_DB_PATH = "/var/lib/coffee-bot/coffee.db"

# Pairing weeks (Mondays). Admins can skip more weeks at runtime (`/coffee admin skip`).
FIRST_WEEK = date(2026, 12, 14)
LAST_WEEK = date(2027, 2, 8)
BREAK_WEEKS = frozenset({date(2026, 12, 21), date(2026, 12, 28)})


@dataclass(frozen=True)
class Config:
    slack_bot_token: str
    slack_app_token: str
    secret_key: str
    base_url: str
    db_path: str
    admin_ids: frozenset[str]
    first_week: date = FIRST_WEEK
    last_week: date = LAST_WEEK
    skip_weeks: frozenset[date] = BREAK_WEEKS
    fixed_now: datetime | None = None  # NOW=... for testing runs

    @classmethod
    def from_env(cls) -> Config:
        env = os.environ
        now = env.get("NOW")
        if len(env.get("SECRET_KEY", "")) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters. Generate one: openssl rand -hex 32")
        return cls(
            slack_bot_token=env["SLACK_BOT_TOKEN"],
            slack_app_token=env["SLACK_APP_TOKEN"],
            secret_key=env["SECRET_KEY"],
            base_url=env.get("BASE_URL", "http://localhost:8001").rstrip("/"),
            db_path=env.get("DB_PATH", DEFAULT_DB_PATH),
            admin_ids=frozenset(s.strip() for s in env.get("ADMIN_SLACK_IDS", "").split(",") if s.strip()),
            fixed_now=datetime.fromisoformat(now).replace(tzinfo=TZ) if now else None,
        )

    def now(self) -> datetime:
        return self.fixed_now or datetime.now(TZ)
