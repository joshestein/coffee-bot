"""Settings from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime

from coffee.schedule import TZ


def _dates(raw: str) -> frozenset[date]:
    return frozenset(date.fromisoformat(s.strip()) for s in raw.split(",") if s.strip())


@dataclass(frozen=True)
class Config:
    slack_bot_token: str
    slack_app_token: str
    secret_key: str
    base_url: str
    db_path: str
    admin_ids: frozenset[str]
    first_week: date
    last_week: date
    skip_weeks: frozenset[date]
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
            db_path=env.get("DB_PATH", "/data/coffee.db"),
            admin_ids=frozenset(s.strip() for s in env.get("ADMIN_SLACK_IDS", "").split(",") if s.strip()),
            first_week=date.fromisoformat(env.get("FIRST_WEEK", "2026-12-14")),
            last_week=date.fromisoformat(env.get("LAST_WEEK", "2027-02-08")),
            skip_weeks=_dates(env.get("SKIP_WEEKS", "2026-12-21,2026-12-28")),
            fixed_now=datetime.fromisoformat(now).replace(tzinfo=TZ) if now else None,
        )

    def now(self) -> datetime:
        return self.fixed_now or datetime.now(TZ)
