"""The availability page: a signed link from Slack opens a weekly grid plus away dates."""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from coffee import run
from coffee.config import Config
from coffee.db import DB
from coffee.schedule import SLOTS_PER_DAY, WEEKDAYS
from coffee.slack_app import announce_cancel, fmt_slot, publish_home
from coffee.tokens import read_token

log = logging.getLogger(__name__)

PAGE = (Path(__file__).parent / "templates" / "availability.html").read_text()
MAX_AWAY_DAYS = 120
HEADERS = {
    # The token is in the URL: never send it to another site as a Referer.
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
}


class BadInput(ValueError):
    pass


def parse_availability(body: dict, cfg: Config) -> tuple[set[tuple[int, int]], set[date], list[int]]:
    """(pattern, away, coffee ids to cancel) from the page's JSON, or BadInput."""
    if not isinstance(body, dict):
        raise BadInput("Couldn't read that. Reload the page and try again.")
    try:
        pattern = {(int(d), int(s)) for d, s in body.get("pattern", [])}
        away = {date.fromisoformat(d) for d in body.get("away", [])}
        cancel = [int(i) for i in body.get("cancel", [])]
    except (TypeError, ValueError):
        raise BadInput("Couldn't read that. Reload the page and try again.") from None
    if any(d not in WEEKDAYS or not 0 <= s < SLOTS_PER_DAY for d, s in pattern):
        raise BadInput("Some slots are outside Mon–Fri, 09:00–18:00.")
    if len(away) > MAX_AWAY_DAYS:
        raise BadInput(f"At most {MAX_AWAY_DAYS} away days.")
    return pattern, away, cancel


def create_app(db: DB, cfg: Config, client: WebClient) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    def page(data: dict, status: int = 200) -> HTMLResponse:
        payload = json.dumps(data).replace("</", "<\\/")  # safe inside <script>
        return HTMLResponse(PAGE.replace("{{DATA}}", payload), status, headers=HEADERS)

    def user_for(token: str) -> str | None:
        user = read_token(cfg.secret_key, token)
        return user if user and db.person(user) else None

    def coffee_summary(user: str, coffees) -> list[dict]:
        return [{"id": c.id, "when": fmt_slot(c.start),
                 "with": (db.person(c.partner_of(user)) or {"name": "your partner"})["name"]}
                for c in coffees]

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/a/{token}", response_class=HTMLResponse)
    def show(token: str):
        if not (user := user_for(token)):
            return page({"error": "expired"}, 401)
        pattern, away = db.availability(user)
        today = cfg.now().date()
        return page({
            "name": db.person(user)["name"].split()[0],
            "pattern": sorted(pattern),
            "away": sorted(d.isoformat() for d in away if d >= today),
            "today": today.isoformat(),
            "lastDay": (cfg.last_week + timedelta(days=4)).isoformat(),  # Friday of the last pairing week
        })

    @app.post("/a/{token}")
    async def save(token: str, request: Request):
        if not (user := user_for(token)):
            return JSONResponse({"error": "This link has expired. Type /coffee in Slack for a new one."}, 401,
                                headers=HEADERS)
        try:
            pattern, away, confirmed = parse_availability(await request.json(), cfg)
        except (BadInput, ValueError) as e:
            msg = str(e) if isinstance(e, BadInput) else "Couldn't read that. Reload the page and try again."
            return JSONResponse({"error": msg}, 400, headers=HEADERS)

        now = cfg.now()
        clashing = run.clashes(db, user, pattern, away, now)
        if unconfirmed := [c for c in clashing if c.id not in confirmed]:
            return JSONResponse({"clashes": coffee_summary(user, unconfirmed)}, 409, headers=HEADERS)

        db.set_availability(user, pattern, away, now)
        for c in clashing:
            if cancelled := run.cancel(db, c.id):
                try:
                    announce_cancel(client, cancelled, f"<@{user}> is no longer free then, so this coffee is "
                                                       "cancelled. You'll both be matched again next week.")
                except SlackApiError as e:
                    log.warning("cancel notice for coffee %s failed: %s", c.id, e.response.get("error"))
        try:
            publish_home(client, db, cfg, user)
        except SlackApiError as e:
            log.warning("home refresh for %s failed: %s", user, e.response.get("error"))
        return JSONResponse({"ok": True, "cancelled": len(clashing)}, headers=HEADERS)

    return app
