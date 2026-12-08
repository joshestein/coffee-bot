"""Slack UI: /coffee, the Home tab, match messages and admin controls."""

from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime
from functools import lru_cache
from html import escape
from http.client import IncompleteRead
from urllib.parse import urlencode

from slack_bolt import App
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from coffee import run
from coffee.config import Config
from coffee.db import DB, Coffee
from coffee.roster import add_person
from coffee.run import Proposal, RoundError
from coffee.schedule import FREQUENCIES, TZ, monday_of, preview_at, week_for_run
from coffee.tokens import availability_url

log = logging.getLogger(__name__)

FREQUENCY_LABELS = {
    "twice_weekly": "2 coffees per week",
    "weekly": "1 coffee per week",
    "biweekly": "1 coffee every 2 weeks",
    "monthly": "1 coffee every 4 weeks",
}
assert set(FREQUENCY_LABELS) == set(FREQUENCIES)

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


@lru_cache(maxsize=1)
def workspace_id(client: WebClient) -> str:
    return client.auth_test()["team_id"]


def calendar_url(coffee: Coffee, db: DB, channel: str, team: str) -> str:
    names = [db.person(user)["name"] for user in (coffee.a, coffee.b)]
    start = coffee.start.astimezone(UTC)
    end = run.coffee_end(start)
    conversation = urlencode({"team": team, "channel": channel})
    query = urlencode({
        "action": "TEMPLATE",
        "text": f"Coffee: {names[0]} & {names[1]}",
        "dates": f"{start:%Y%m%dT%H%M%SZ}/{end:%Y%m%dT%H%M%SZ}",
        "stz": TZ.key,
        "etz": TZ.key,
        "details": f"https://slack.com/app_redirect?{conversation}",
    })
    return f"https://calendar.google.com/calendar/r/eventedit?{query}"


def match_blocks(coffee: Coffee, db: DB, channel: str, team: str) -> list[dict]:
    calendar = escape(calendar_url(coffee, db, channel, team), quote=False)
    return [
        section(
            f"☕ <@{coffee.a}> × <@{coffee.b}>: *{fmt_slot(coffee.start)}*\n"
            f"<{calendar}|Add to my Google Calendar>\n{MEET_HINT}"
        ),
        {
            "type": "actions",
            "elements": [
                button("Reschedule this coffee", "reschedule", str(coffee.id), style="primary"),
                button("Can't do this week", "cancel", str(coffee.id), style="danger"),
                button("Edit my weekly availability", "avail_link"),
            ],
        },
    ]


def preview_blocks(week: date, p: Proposal) -> list[dict]:
    lines = [f"• <@{c.a}> × <@{c.b}>: {fmt_slot(c.start)}" for c in p.coffees]
    text = f"*Proposed coffees for the {fmt_week(week)}* (waiting for an admin to send)\n" + ("\n".join(lines) or "_No pairs._")
    outcome = run.outcomes(p.coffees, p.missed)
    for label, kind in (("\n\n*No match:* ", "none"), ("\n*Fewer than due:* ", "short")):
        if ids := sorted(pid for pid, o in outcome.items() if o == kind):
            text += label + ", ".join(f"<@{m}>" for m in ids)
    w = f"{week.isoformat()}|{p.revision}"
    return [
        section(text),
        {
            "type": "actions",
            "elements": [
                button("Send now", "admin_send", w, style="primary"),
                button("Re-roll", "admin_reroll", w),
            ],
        },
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
        upcoming = db.upcoming_coffees(user, cfg.now())
        options = [
            {"text": {"type": "plain_text", "text": label}, "value": key} for key, label in FREQUENCY_LABELS.items()
        ]
        freq = next((o for o in options if o["value"] == p["frequency"]), options[1])
        status = "⏸️ Paused" if p["paused"] else "✅ Active"
        avail = f"{len(pattern)} half-hour slots a week" if pattern else "⚠️ No availability set yet"
        if away:
            avail += f", away {len(away)} day(s)"
        lines = [f"• {fmt_slot(c.start)} with <@{c.partner_of(user)}>" for c in upcoming]
        blocks = [
            section(f"☕ *Coffee bot*: {status}\n*Availability:* {avail}"),
            {
                "type": "actions",
                "elements": [
                    button(
                        "Set availability",
                        "avail_open",
                        url=availability_url(cfg.base_url, cfg.secret_key, user),
                        style="primary",
                    ),
                    {"type": "static_select", "action_id": "set_frequency", "options": options, "initial_option": freq},
                    button("Resume" if p["paused"] else "Pause", "toggle_pause"),
                ],
            },
            section("*Upcoming coffees*\n" + ("\n".join(lines) or "_None yet._")),
        ]
    return {"type": "home", "blocks": blocks}


# Actions shared by commands, buttons and scheduled jobs --------------------------


def publish_home(client: WebClient, db: DB, cfg: Config, user: str) -> None:
    client.views_publish(user_id=user, view=home_view(db, cfg, user))


def announce_cancel(client: WebClient, coffee: Coffee, text: str) -> None:
    """Strike through a cancelled coffee's match message and say why, in the pair's group DM."""
    if not coffee.ts:
        return  # never announced, so nothing to take back
    cancelled = section(f"~☕ <@{coffee.a}> × <@{coffee.b}>: *{fmt_slot(coffee.start)}*~\nCancelled for this week.")
    client.chat_update(channel=coffee.channel, ts=coffee.ts, text="Coffee cancelled", blocks=[cancelled])
    client.chat_postMessage(channel=coffee.channel, text=f"{text} If you saved it to your calendar, remove it.")


def post_preview(client: WebClient, db: DB, cfg: Config, week: date, reroll: bool = False) -> None:
    p = run.propose(db, cfg, week, reroll=reroll)
    for admin in cfg.admin_ids:
        client.chat_postMessage(channel=admin, text="Coffee preview", blocks=preview_blocks(week, p))


UNREACHABLE_PARTICIPANT = {"user_not_found", "user_disabled"}

# Retryable API failures for reminders and no-match DMs.
RETRYABLE = {"ratelimited", "internal_error", "fatal_error", "service_unavailable", "request_timeout"}


def _retry_delivery(error: SlackApiError | OSError | IncompleteRead) -> bool:
    if isinstance(error, SlackApiError):
        return error.response.get("error") in RETRYABLE
    return True  # The connection failed or the response was truncated.


def notify(client: WebClient, db: DB, cfg: Config, week: date) -> None:
    """Post a sent round's outstanding messages on each scheduled tick.

    Only one tick posts match messages at a time. A post can be repeated if Slack
    accepts it before the bot records delivery and the confirmation is lost.
    A coffee that can't be announced before it starts is cancelled (priority-neutral).
    """
    for c in db.coffees(week, "booked"):
        if c.ts:
            continue
        if c.start <= cfg.now():
            run.cancel(db, c.id)
            continue
        try:
            channel = client.conversations_open(users=f"{c.a},{c.b}")["channel"]["id"]
            blocks = match_blocks(c, db, channel, workspace_id(client))
            msg = client.chat_postMessage(channel=channel, text="You've got a coffee ☕", blocks=blocks, unfurl_links=False)
        except (SlackApiError, OSError, IncompleteRead) as e:
            log.warning("match message for coffee %s failed: %s", c.id, e)
            if isinstance(e, SlackApiError) and e.response.get("error") in UNREACHABLE_PARTICIPANT:
                run.cancel(db, c.id)
            continue
        db.update_coffee(c.id, channel=channel, ts=msg["ts"])
    for pid in db.unnotified(week):
        try:
            client.chat_postMessage(
                channel=pid,
                text=(
                    f"No coffee match for the {fmt_week(week)}, sorry! You'll get first pick next week. "
                    "More free slots make a match likelier."
                ),
            )
        except (SlackApiError, OSError, IncompleteRead) as e:
            log.warning("no-match DM to %s failed: %s", pid, e)
            if _retry_delivery(e):
                continue
        db.mark_notified(week, pid)


def remind(client: WebClient, db: DB, now: datetime) -> None:
    """Post the 15-minute reminders. A failed one is retried next minute if the error may clear."""
    for c in run.coffees_to_remind(db, now):
        try:
            client.chat_postMessage(channel=c.channel, text=f"⏰ Coffee in 15 min ({c.start:%H:%M})!")
        except (SlackApiError, OSError, IncompleteRead) as e:
            log.warning("reminder for coffee %s failed: %s", c.id, e)
            if _retry_delivery(e):
                continue
        db.update_coffee(c.id, reminded=1)


def deliver(db: DB, cfg: Config, week: date, revision: int | None = None) -> str:
    """Book the week's proposal. `tick` posts the messages. Returns a summary for admins."""
    booked = run.send(db, cfg, week, revision)
    noun = "coffee" if len(booked) == 1 else "coffees"
    return f"Booked {len(booked)} {noun} for the {fmt_week(week)}. Messages are queued."


def tick(client: WebClient, db: DB, cfg: Config) -> None:
    """Catch up Friday previews, deliver admin-approved rounds and post reminders."""
    now = cfg.now()
    weeks = run.weeks(cfg, db)
    if week := week_for_run(now.date(), weeks):
        try:
            if now >= preview_at(week) and not db.round(week):
                post_preview(client, db, cfg, week)
        except Exception:  # e.g. MatchingFailed: log it, and still send messages and reminders below
            log.exception("scheduled run for %s failed", week)
    for w in weeks:
        if w >= monday_of(now.date()) and (rnd := db.round(w)) and rnd["status"] == "sent":
            notify(client, db, cfg, w)
    remind(client, db, now)


# Handlers -----------------------------------------------------------------------

HELP = (
    "`/coffee`: get your availability link\n"
    "`/coffee pause` / `/coffee resume`\n"
    "Admins: `/coffee admin preview|send|reroll [YYYY-MM-DD]`, "
    "`/coffee admin skip YYYY-MM-DD`, `/coffee admin add <email> fellow|rm|other [rm_email]`, "
    "`/coffee admin announce`"
)


def register(app: App, db: DB, cfg: Config) -> None:
    def link_text(user: str) -> str:
        return (
            f"Here's your personal availability link (valid 24h, don't share it):\n"
            f"{availability_url(cfg.base_url, cfg.secret_key, user)}"
        )

    def parse_monday(arg: str) -> date:
        try:
            day = date.fromisoformat(arg)
        except ValueError:
            raise RoundError(f"`{arg}` isn't a date. Use `YYYY-MM-DD` (a Monday).") from None
        if day.weekday() != 0:
            raise RoundError(f"{day} is a {day:%A}. Use the Monday of the week.")
        return day

    def target_week(arg: str | None) -> date:
        if arg:
            return parse_monday(arg)
        if week := week_for_run(cfg.now().date(), run.weeks(cfg, db)):
            return week
        raise RoundError("No pairing week coming up in the next 7 days. Pass a date: `YYYY-MM-DD` (a Monday).")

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
            try:
                return respond(admin_cmd(client, command["channel_id"], args[1:]))
            except RoundError as e:
                return respond(str(e))
        respond(HELP)

    def admin_cmd(client, channel, args) -> str:
        sub = args[0] if args else "help"
        if sub in ("preview", "send", "reroll"):
            week = target_week(args[1] if len(args) > 1 else None)
            if sub == "preview":
                post_preview(client, db, cfg, week)
                return f"Preview for the {fmt_week(week)} sent to admins."
            if sub == "reroll":
                post_preview(client, db, cfg, week, reroll=True)
                return f"Re-rolled the {fmt_week(week)}."
            return deliver(db, cfg, week)
        if sub == "skip" and len(args) == 2:
            week = parse_monday(args[1])
            run.skip(db, week)
            return f"The {fmt_week(week)} will be skipped."
        if sub == "add" and len(args) >= 3:
            return add_person(client, db, args[1], args[2], args[3] if len(args) > 3 else None)
        if sub == "announce":
            try:
                client.chat_postMessage(
                    channel=channel,
                    text="Coffee bot",
                    blocks=[
                        section(
                            "☕ Coffee Bot is here! Get paired with other participants for 30-minute coffees "
                            "at the office. Click *Join coffee* to get started. You can set your availability "
                            "and choose how often you’d like to meet. The bot will match you with someone "
                            "and DM you both a time that works."
                        ),
                        {"type": "actions", "elements": [button("Join coffee", "join", style="primary")]},
                    ],
                )
            except SlackApiError as e:
                if e.response["error"] in ("not_in_channel", "channel_not_found"):
                    return "I'm not in this channel. Run `/invite @coffee`, then try again."
                raise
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
            return respond(
                response_type="ephemeral",
                replace_original=False,
                text="You're not on the coffee roster yet. Ask an admin to add you.",
            )
        db.update_person(user, cfg.now(), joined=1)
        publish_home(client, db, cfg, user)
        client.chat_postMessage(
            channel=user,
            text=(
                "Welcome to Coffee Bot ☕ Use the link below to choose when you’re free.\n"
                "• For a new link later, select *Set availability* in the *Home* tab, or type `/coffee` in any other chat.\n"
                "• To change how often you meet or to pause, open the *Home* tab at the top of this chat.\n\n"
                + link_text(user)
            ),
        )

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
            return respond(
                response_type="ephemeral",
                replace_original=False,
                text="No other slot this week where you're both free. You could use *Can't do this week*.",
            )
        respond(
            response_type="ephemeral",
            replace_original=False,
            text="Pick a new time",
            blocks=[
                section("Pick a new time:"),
                {
                    "type": "actions",
                    "elements": [
                        button(fmt_slot(s), f"reschedule_pick_{i}", f"{coffee_id}|{s.isoformat()}")
                        for i, s in enumerate(options)
                    ],
                },
            ],
        )

    @app.action(re.compile(r"^reschedule_pick_\d$"))
    def reschedule_pick(ack, body, respond, client):
        ack()
        coffee_id, iso = body["actions"][0]["value"].split("|")
        if not (coffee := run.reschedule(db, int(coffee_id), datetime.fromisoformat(iso), cfg.now())):
            return respond(replace_original=True, text="That slot's no longer available.")
        blocks = match_blocks(coffee, db, coffee.channel, body["team"]["id"])
        client.chat_update(channel=coffee.channel, ts=coffee.ts, text="Coffee rescheduled", blocks=blocks)
        client.chat_postMessage(
            channel=coffee.channel,
            text=(
                f"🔁 <@{body['user']['id']}> moved this coffee to *{fmt_slot(coffee.start)}*. "
                "If you saved it to your calendar, move it to this time."
            ),
        )
        respond(delete_original=True)

    @app.action("cancel")
    def cancel(ack, body, client):
        ack()
        if not (coffee := run.cancel(db, int(body["actions"][0]["value"]))):
            return
        announce_cancel(
            client,
            coffee,
            f"<@{body['user']['id']}> cancelled this coffee. You’ll each be eligible for a different partner next pairing week.",
        )

    def admin_button(action_id: str):
        """Register an admin preview button. The handler gets (client, respond, week, revision);
        a RoundError becomes the reply."""

        def wrap(fn):
            @app.action(action_id)
            def handler(ack, body, client, respond):
                ack()
                if body["user"]["id"] not in cfg.admin_ids:
                    return
                week, revision = body["actions"][0]["value"].split("|")
                try:
                    fn(client, respond, date.fromisoformat(week), int(revision))
                except RoundError as e:
                    respond(replace_original=False, text=str(e))

            return handler

        return wrap

    @admin_button("admin_send")
    def admin_send(client, respond, week, revision):
        respond(replace_original=False, text=deliver(db, cfg, week, revision))

    @admin_button("admin_reroll")
    def admin_reroll(client, respond, week, revision):
        p = run.propose(db, cfg, week, reroll=True, revision=revision)
        respond(replace_original=True, text="Coffee preview", blocks=preview_blocks(week, p))

    @app.action("admin_hold")  # Buttons on previews posted before manual sending.
    def legacy_hold(ack, respond):
        ack()
        respond(replace_original=False, text="Coffee rounds only send when an admin selects *Send now*.")
