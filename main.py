"""Entry point: Slack (Socket Mode) plus the scheduled jobs."""

import logging
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from coffee.config import Config
from coffee.db import DB
from coffee.schedule import TZ
from coffee.slack_app import register, remind, tick


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    cfg = Config.from_env()
    db = DB(cfg.db_path)
    app = App(token=cfg.slack_bot_token)
    register(app, db, cfg)

    # tick does the Friday preview and send, and catches up on them at startup.
    sched = BackgroundScheduler(timezone=TZ)
    sched.add_job(tick, "interval", minutes=1, args=(app.client, db, cfg), next_run_time=datetime.now(TZ))
    sched.add_job(remind, "interval", minutes=1, args=(app.client, db, cfg))
    sched.start()

    SocketModeHandler(app, cfg.slack_app_token).start()


if __name__ == "__main__":
    main()
