"""Entry point: Slack (Socket Mode) plus the scheduled jobs."""

import logging
import os
from datetime import datetime

import uvicorn
from apscheduler.schedulers.background import BackgroundScheduler
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

from coffee.backup import backup
from coffee.config import Config
from coffee.db import DB
from coffee.schedule import TZ
from coffee.slack_app import register, tick
from coffee.web import create_app


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    cfg = Config.from_env()
    db = DB(cfg.db_path)
    app = App(token=cfg.slack_bot_token)
    register(app, db, cfg)

    # tick does the Friday preview, queued messages and reminders, and catches up at startup.
    sched = BackgroundScheduler(timezone=TZ)
    sched.add_job(tick, "interval", minutes=1, args=(app.client, db, cfg), next_run_time=datetime.now(TZ))
    sched.add_job(backup, "cron", hour=3, minute=17, args=(cfg.db_path,))
    sched.start()

    SocketModeHandler(app, cfg.slack_app_token).connect()  # Slack runs in background threads
    uvicorn.run(
        create_app(db, cfg, app.client),
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "8001")),
        proxy_headers=True,
        log_level="info",
        access_log=False,
    )  # paths carry login tokens: never log them


if __name__ == "__main__":
    main()
