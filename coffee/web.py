"""The availability page: a signed link from Slack opens a weekly grid plus away dates."""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from coffee.config import Config
from coffee.db import DB
from coffee.schedule import SLOTS_PER_DAY, WEEKDAYS, week_slots
from coffee.slack_app import FREQUENCY_LABELS, fmt_slot, publish_home
from coffee.tokens import read_token

log = logging.getLogger(__name__)

TEMPLATES = Path(__file__).parent / "templates"
PAGE = (TEMPLATES / "availability.html").read_text()
LANDING_PAGE = (TEMPLATES / "landing.html").read_text()
MAX_AWAY_DAYS = 120
HEADERS = {
    # The token is in the URL: never send it to another site as a Referer.
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
}


class BadInput(ValueError):
    pass


def parse_availability(body: dict) -> tuple[set[tuple[int, int]], set[date]]:
    if not isinstance(body, dict):
        raise BadInput("Couldn't read that. Reload the page and try again.")
    try:
        pattern = {(int(d), int(s)) for d, s in body.get("pattern", [])}
        away = {date.fromisoformat(d) for d in body.get("away", [])}
    except (TypeError, ValueError):
        raise BadInput("Couldn't read that. Reload the page and try again.") from None
    if any(d not in WEEKDAYS or not 0 <= s < SLOTS_PER_DAY for d, s in pattern):
        raise BadInput("Some slots are outside Mon–Fri, 09:00–18:00.")
    if len(away) > MAX_AWAY_DAYS:
        raise BadInput(f"At most {MAX_AWAY_DAYS} away days.")
    return pattern, away


def create_app(db: DB, cfg: Config, client: WebClient) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")

    def page(data: dict, status: int = 200) -> HTMLResponse:
        payload = json.dumps(data).replace("</", "<\\/")  # safe inside <script>
        return HTMLResponse(PAGE.replace("{{DATA}}", payload), status, headers=HEADERS)

    def user_for(token: str) -> str | None:
        user = read_token(cfg.secret_key, token)
        return user if user and db.person(user) else None

    @app.get("/", response_class=HTMLResponse)
    def landing():
        return HTMLResponse(LANDING_PAGE, headers=HEADERS)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/a/{token}", response_class=HTMLResponse)
    def show(token: str):
        user = read_token(cfg.secret_key, token)
        if not user or not (person := db.person(user)):
            return page({"error": "expired"}, 401)
        pattern, away = db.availability(user)
        today = cfg.now().date()
        return page(
            {
                "frequencyLabel": FREQUENCY_LABELS[person["frequency"]],
                "pattern": sorted(pattern),
                "away": sorted(d.isoformat() for d in away if d >= today),
                "today": today.isoformat(),
                "maxAwayDays": MAX_AWAY_DAYS,
                "lastDay": (cfg.last_week + timedelta(days=4)).isoformat(),  # Friday of the last pairing week
            }
        )

    @app.post("/a/{token}")
    async def save(request: Request, user: str | None = Depends(user_for)):
        if not user:
            return JSONResponse(
                {"error": "This link has expired. Type /coffee in Slack for a new one."}, 401, headers=HEADERS
            )
        try:
            pattern, away = parse_availability(await request.json())
        except BadInput as e:
            return JSONResponse({"error": str(e)}, 400, headers=HEADERS)
        except ValueError:
            return JSONResponse({"error": "Couldn't read that. Reload the page and try again."}, 400, headers=HEADERS)
        return await run_in_threadpool(save_changes, user, pattern, away)

    def save_changes(user: str, pattern: set[tuple[int, int]], away: set[date]):
        now = cfg.now()
        with db.tx(immediate=True) as c:
            db.set_availability(user, pattern, away, now, c)
            conflicts = [
                fmt_slot(coffee.start)
                for coffee in db.upcoming_coffees(user, now, c)
                if coffee.start not in week_slots(coffee.week, pattern, away)
            ]
        try:
            publish_home(client, db, cfg, user)
        except SlackApiError as e:
            log.warning("home refresh for %s failed: %s", user, e.response.get("error"))
        return JSONResponse({"ok": True, "conflicts": conflicts}, headers=HEADERS)

    return app
