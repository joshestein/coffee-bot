"""Slack UI: /coffee, the Home tab, match messages and admin controls."""

from __future__ import annotations

import logging
import re
from datetime import date, datetime

from slack_bolt import App
from slack_sdk import WebClient

from coffee import run
from coffee.config import Config
from coffee.db import DB
from coffee.schedule import FREQUENCIES, week_for_run
from coffee.tokens import availability_url

log = logging.getLogger(__name__)

FREQUENCY_LABELS = {
    "twice_weekly": "2 per week",
    "weekly": "Every week",
    "biweekly": "Every 2 weeks",
    "monthly": "Once a month",
}
assert set(FREQUENCY_LABELS) == set(FREQUENCIES) - {"paused"}

MEET_HINT = "Meet in the office kitchen at 50 Kloof St, or grab a coffee nearby."


# Formatting -------------------------------------------------------------------


def fmt_slot(start: datetime) -> str:
    end = run.coffee_end(start)
    return f"{start:%a %-d %b, %H:%M}–{end:%H:%M}"


def fmt_week(week: date) -> str:
    return f"week of {week:%a %-d %b}"


def button(text: str, action_id: str, value: str = "", style: str | None = None, url: str | None = None) -> dict:
    b = {"type": "button", "text": {"type": "plain_text", "text": text}, "action_id": action_id}
    if value:
        b["value"] = value
    if style:
        b["style"] = style
    if url:
        b["url"] = url
    return b


def section(text: str) -> dict:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def match_blocks(coffee) -> list[dict]:
    start = datetime.fromisoformat(coffee["start"])
    if coffee["status"] == "cancelled":
        return [section(f"~☕ <@{coffee['a']}> × <@{coffee['b']}>: *{fmt_slot(start)}*~\nCancelled for this week.")]
    return [
        section(f"☕ <@{coffee['a']}> × <@{coffee['b']}>: *{fmt_slot(start)}*\n{MEET_HINT}"),
        {"type": "actions", "elements": [
            button("Reschedule", "reschedule", str(coffee["id"])),
            button("Can't do this week", "cancel", str(coffee["id"]), style="danger"),
            button("Update availability", "avail_link"),
        ]},
    ]


def preview_blocks(week: date, coffees, missed: list[str]) -> list[dict]:
    lines = [f"• <@{c['a']}> × <@{c['b']}>: {fmt_slot(datetime.fromisoformat(c['start']))}" for c in coffees]
    text = f"*Proposed coffees for the {fmt_week(week)}* (sends at 12:00 unless held)\n" + ("\n".join(lines) or "_No pairs._")
    if missed:
        text += "\n\n*No match:* " + ", ".join(f"<@{m}>" for m in missed)
    w = week.isoformat()
    return [
        section(text),
        {"type": "actions", "elements": [
            button("Send now", "admin_send", w, style="primary"),
            button("Re-roll", "admin_reroll", w),
            button("Hold", "admin_hold", w, style="danger"),
        ]},
    ]


def home_view(db: DB, cfg: Config, user: str) -> dict:
    p = db.person(user)
    if not p:
        blocks = [section("☕ *Coffee bot*\nYou're not on the coffee roster yet. Ask an admin to add you.")]
    elif not p["joined"]:
        blocks = [
            section("☕ *Coffee bot*\nGet paired for 30-min coffees with other fellows and RMs."),
            {"type": "actions", "elements": [button("Join coffee", "join", style="primary")]},
        ]
    else:
        pattern, away = db.availability(user)
        upcoming = [c for c in db.coffees(status="booked") if user in (c["a"], c["b"])
                    and datetime.fromisoformat(c["start"]) > cfg.now()]
        options = [{"text": {"type": "plain_text", "text": label}, "value": key}
                   for key, label in FREQUENCY_LABELS.items()]
        freq = next((o for o in options if o["value"] == p["frequency"]), options[1])
        status = "⏸️ Paused" if p["paused"] else "✅ Active"
        avail = f"{len(pattern)} half-hour slots a week" if pattern else "⚠️ No availability set yet"
        if away:
            avail += f", away {len(away)} day(s)"
        lines = [f"• {fmt_slot(datetime.fromisoformat(c['start']))} with <@{c['b'] if c['a'] == user else c['a']}>"
                 for c in upcoming]
        blocks = [
            section(f"☕ *Coffee bot*: {status}\n*Availability:* {avail}"),
            {"type": "actions", "elements": [
                button("Set availability", "avail_open", url=availability_url(cfg.base_url, cfg.secret_key, user),
                       style="primary"),
                {"type": "static_select", "action_id": "set_frequency", "options": options, "initial_option": freq},
                button("Resume" if p["paused"] else "Pause", "toggle_pause"),
            ]},
            section("*Upcoming coffees*\n" + ("\n".join(lines) or "_None yet._")),
        ]
    return {"type": "home", "blocks": blocks}


# Actions shared by commands, buttons and scheduled jobs --------------------------


def publish_home(client: WebClient, db: DB, cfg: Config, user: str) -> None:
    client.views_publish(user_id=user, view=home_view(db, cfg, user))


def post_preview(client: WebClient, db: DB, cfg: Config, week: date, reroll: bool = False) -> None:
    coffees = run.propose(db, week, run.weeks(cfg, db), cfg.now(), reroll=reroll)
    missed = [s for s in db.round(week)["shortfall"].split(",") if s]
    for admin in cfg.admin_ids:
        client.chat_postMessage(channel=admin, text="Coffee preview", blocks=preview_blocks(week, coffees, missed))


def deliver(client: WebClient, db: DB, cfg: Config, week: date) -> int:
    """Book the week's proposal and message everyone. Returns coffees booked."""
    booked, missed = run.send(db, week)
    for c in booked:
        channel = client.conversations_open(users=f"{c['a']},{c['b']}")["channel"]["id"]
        msg = client.chat_postMessage(channel=channel, text="You've got a coffee ☕", blocks=match_blocks(c))
        db.update_coffee(c["id"], channel=channel, ts=msg["ts"])
    for pid in missed:
        client.chat_postMessage(channel=pid, text=(
            f"No coffee match for the {fmt_week(week)}, sorry! You'll get first pick next week. "
            "More free slots make a match likelier."))
    return len(booked)


def remind(client: WebClient, db: DB, cfg: Config) -> None:
    for c in run.coffees_to_remind(db, cfg.now()):
        start = datetime.fromisoformat(c["start"])
        client.chat_postMessage(channel=c["channel"], text=f"⏰ Coffee in 15 min ({start:%H:%M})!")
        db.update_coffee(c["id"], reminded=1)


# Handlers -----------------------------------------------------------------------

HELP = (
    "`/coffee`: get your availability link\n"
    "`/coffee pause` / `/coffee resume`\n"
    "Admins: `/coffee admin preview|send|reroll|hold [YYYY-MM-DD]`, "
    "`/coffee admin skip YYYY-MM-DD`, `/coffee admin add <email> fellow|rm [rm_email]`, "
    "`/coffee admin announce`"
)


def register(app: App, db: DB, cfg: Config) -> None:
    def link_text(user: str) -> str:
        return (f"Here's your personal availability link (valid 24h, don't share it):\n"
                f"{availability_url(cfg.base_url, cfg.secret_key, user)}")

    def target_week(arg: str | None) -> date | None:
        return date.fromisoformat(arg) if arg else week_for_run(cfg.now().date(), run.weeks(cfg, db))

    @app.command("/coffee")
    def coffee_cmd(ack, command, respond, client):
        ack()
        user, args = command["user_id"], command.get("text", "").split()
        if not args:
            if not db.person(user):
                return respond("You're not on the coffee roster yet. Ask an admin to add you.")
            respond(link_text(user))
            return publish_home(client, db, cfg, user)
        if args[0] in ("pause", "resume") and db.person(user):
            db.update_person(user, cfg.now(), paused=int(args[0] == "pause"))
            publish_home(client, db, cfg, user)
            return respond("Paused ⏸️" if args[0] == "pause" else "Resumed ✅")
        if args[0] == "admin" and user in cfg.admin_ids:
            return respond(admin_cmd(client, user, command["channel_id"], args[1:]))
        respond(HELP)

    def admin_cmd(client, user, channel, args) -> str:
        sub = args[0] if args else "help"
        if sub in ("preview", "send", "reroll", "hold"):
            week = target_week(args[1] if len(args) > 1 else None)
            if not week:
                return "No pairing week coming up in the next 7 days. Pass a date: `YYYY-MM-DD` (a Monday)."
            if sub == "preview":
                post_preview(client, db, cfg, week)
                return f"Preview for the {fmt_week(week)} sent to admins."
            if sub == "reroll":
                post_preview(client, db, cfg, week, reroll=True)
                return f"Re-rolled the {fmt_week(week)}."
            if sub == "hold":
                db.set_round_status(week, "held")
                return f"Held the {fmt_week(week)}. Use `/coffee admin send` to send it."
            return f"Sent {deliver(client, db, cfg, week)} coffees for the {fmt_week(week)}."
        if sub == "skip" and len(args) == 2:
            db.add_skip_week(date.fromisoformat(args[1]))
            return f"Week of {args[1]} will be skipped."
        if sub == "add" and len(args) >= 3:
            from coffee.roster import add_person
            return add_person(client, db, args[1], args[2], args[3] if len(args) > 3 else None)
        if sub == "announce":
            client.chat_postMessage(channel=channel, text="Coffee bot", blocks=[
                section("☕ *Coffee bot is here!* Get paired with other fellows and RMs for 30-min coffees "
                        "at the office. Pick how often and when you're free, and the bot books the slot."),
                {"type": "actions", "elements": [button("Join coffee", "join", style="primary")]},
            ])
            return "Announced."
        return HELP

    @app.event("app_home_opened")
    def home_opened(event, client):
        publish_home(client, db, cfg, event["user"])

    @app.action("join")
    def join(ack, body, client, respond):
        ack()
        user = body["user"]["id"]
        if not db.person(user):
            return respond(response_type="ephemeral", replace_original=False,
                           text="You're not on the coffee roster yet. Ask an admin to add you.")
        db.update_person(user, cfg.now(), joined=1)
        publish_home(client, db, cfg, user)
        client.chat_postMessage(channel=user, text=(
            "Welcome to coffee bot ☕ Set your free slots and how often you'd like coffee "
            "on my *Home* tab, or here:\n" + link_text(user)))

    @app.action("set_frequency")
    def set_frequency(ack, body, client):
        ack()
        user = body["user"]["id"]
        db.update_person(user, cfg.now(), frequency=body["actions"][0]["selected_option"]["value"])
        publish_home(client, db, cfg, user)

    @app.action("toggle_pause")
    def toggle_pause(ack, body, client):
        ack()
        user = body["user"]["id"]
        db.update_person(user, cfg.now(), paused=int(not db.person(user)["paused"]))
        publish_home(client, db, cfg, user)

    @app.action("avail_open")
    def avail_open(ack):
        ack()  # URL button: Slack opens the link, nothing to do

    @app.action("avail_link")
    def avail_link(ack, body, respond):
        ack()
        respond(response_type="ephemeral", replace_original=False, text=link_text(body["user"]["id"]))

    @app.action("reschedule")
    def reschedule(ack, body, respond):
        ack()
        coffee_id = int(body["actions"][0]["value"])
        options = run.reschedule_options(db, coffee_id, cfg.now())
        if not options:
            return respond(response_type="ephemeral", replace_original=False,
                           text="No other slot this week where you're both free. You could use *Can't do this week*.")
        respond(response_type="ephemeral", replace_original=False, text="Pick a new time", blocks=[
            section("Pick a new time:"),
            {"type": "actions", "elements": [
                button(fmt_slot(s), f"reschedule_pick_{i}", f"{coffee_id}|{s.isoformat()}")
                for i, s in enumerate(options)
            ]},
        ])

    @app.action(re.compile(r"^reschedule_pick_\d$"))
    def reschedule_pick(ack, body, respond, client):
        ack()
        coffee_id, iso = body["actions"][0]["value"].split("|")
        coffee = db.coffee(int(coffee_id))
        if coffee["status"] != "booked" or datetime.fromisoformat(iso) not in run.reschedule_options(
                db, coffee["id"], cfg.now(), limit=100):
            return respond(replace_original=True, text="That slot's no longer available.")
        db.update_coffee(coffee["id"], start=iso, reminded=0)
        coffee = db.coffee(coffee["id"])
        client.chat_update(channel=coffee["channel"], ts=coffee["ts"], text="Coffee rescheduled",
                           blocks=match_blocks(coffee))
        client.chat_postMessage(channel=coffee["channel"], text=(
            f"🔁 <@{body['user']['id']}> moved this coffee to *{fmt_slot(datetime.fromisoformat(iso))}*."))
        respond(delete_original=True)

    @app.action("cancel")
    def cancel(ack, body, client):
        ack()
        coffee = db.coffee(int(body["actions"][0]["value"]))
        if coffee["status"] != "booked":
            return
        db.update_coffee(coffee["id"], status="cancelled")
        coffee = db.coffee(coffee["id"])
        client.chat_update(channel=coffee["channel"], ts=coffee["ts"], text="Coffee cancelled",
                           blocks=match_blocks(coffee))
        client.chat_postMessage(channel=coffee["channel"], text=(
            f"<@{body['user']['id']}> can't make it this week. No worries, you'll both be matched again next week."))

    def admin_action(body) -> tuple[str, date] | None:
        user = body["user"]["id"]
        return (user, date.fromisoformat(body["actions"][0]["value"])) if user in cfg.admin_ids else None

    @app.action("admin_send")
    def admin_send(ack, body, client, respond):
        ack()
        if (a := admin_action(body)) and db.round(a[1])["status"] != "sent":
            n = deliver(client, db, cfg, a[1])
            respond(replace_original=False, text=f"Sent {n} coffees for the {fmt_week(a[1])}.")

    @app.action("admin_reroll")
    def admin_reroll(ack, body, client, respond):
        ack()
        if (a := admin_action(body)) and db.round(a[1])["status"] != "sent":
            coffees = run.propose(db, a[1], run.weeks(cfg, db), cfg.now(), reroll=True)
            missed = [s for s in db.round(a[1])["shortfall"].split(",") if s]
            respond(replace_original=True, text="Coffee preview", blocks=preview_blocks(a[1], coffees, missed))

    @app.action("admin_hold")
    def admin_hold(ack, body, respond):
        ack()
        if (a := admin_action(body)) and db.round(a[1])["status"] != "sent":
            db.set_round_status(a[1], "held")
            respond(replace_original=False, text="Held. Use `/coffee admin send` when ready.")
