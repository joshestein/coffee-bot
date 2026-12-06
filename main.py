"""Entry point: Slack (Socket Mode) plus the scheduled jobs."""

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from coffee import run
from coffee.config import Config
from coffee.db import DB
from coffee.schedule import TZ, week_for_run
from coffee.slack_app import deliver, post_preview, register, remind

log = logging.getLogger("coffee")


def friday_preview(app: App, db: DB, cfg: Config) -> None:
    week = week_for_run(cfg.now().date(), run.weeks(cfg, db))
    if week and not db.round(week):
        post_preview(app.client, db, cfg, week)


def friday_send(app: App, db: DB, cfg: Config) -> None:
    week = week_for_run(cfg.now().date(), run.weeks(cfg, db))
    if not week:
        return
    if not db.round(week):  # the 10:00 preview didn't run (e.g. bot was down)
        post_preview(app.client, db, cfg, week)
    if db.round(week)["status"] == "proposed":
        deliver(app.client, db, cfg, week, include_held=False)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    cfg = Config.from_env()
    db = DB(cfg.db_path)
    app = App(token=cfg.slack_bot_token)
    register(app, db, cfg)

    # Run a missed Friday job if the bot comes back within the hour.
    sched = BackgroundScheduler(timezone=TZ, job_defaults={"misfire_grace_time": 3600, "coalesce": True})
    sched.add_job(friday_preview, "cron", day_of_week="fri", hour=10, args=(app, db, cfg))
    sched.add_job(friday_send, "cron", day_of_week="fri", hour=12, args=(app, db, cfg))
    sched.add_job(remind, "interval", minutes=1, args=(app.client, db, cfg))
    sched.start()

    SocketModeHandler(app, cfg.slack_app_token).start()


if __name__ == "__main__":
    main()
