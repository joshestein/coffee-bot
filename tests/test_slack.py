from dataclasses import replace
from datetime import datetime, timedelta

from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest
from slack_sdk.errors import SlackApiError

from coffee import run
from coffee.config import Config
from coffee.db import Coffee
from coffee.matching import MatchingFailed
from coffee.run import Proposal
from coffee.schedule import TZ
from coffee.slack_app import announce_cancel, deliver, home_view, match_blocks, notify, preview_blocks, tick
from coffee.tokens import read_token
from tests.test_run import FRI, W1, W2, add, config


class FakeClient:
    def __init__(self, fail_posts: int = 0, error: str | Exception = "ratelimited"):
        self.calls = []
        self.fail_posts = fail_posts  # fail this many chat_postMessage calls first
        self.error = error

    def _record(self, name, **kw):
        if name == "chat_postMessage" and self.fail_posts:
            self.fail_posts -= 1
            if isinstance(self.error, Exception):
                raise self.error
            raise SlackApiError("boom", {"ok": False, "error": self.error})
        self.calls.append((name, kw))
        if name == "auth_test":
            return {"team_id": "T123"}
        return {"channel": {"id": "G" + kw.get("users", "").replace(",", "")}, "ts": str(len(self.calls))}

    def __getattr__(self, name):
        return lambda **kw: self._record(name, **kw)


def posts(client):
    return [kw for name, kw in client.calls if name == "chat_postMessage"]


def test_deliver_posts_group_dms_and_no_match(db):
    for s in "abc":
        add(db, s)
    run.propose(db, config(), W1)
    assert deliver(db, config(), W1) == "Booked 1 coffee for the week of Mon 7 Dec. Messages are queued."
    client = FakeClient()
    notify(client, db, config(), W1)
    opened = [kw["users"] for name, kw in client.calls if name == "conversations_open"]
    assert len(opened) == 1
    (c,) = db.coffees(W1, "booked")
    assert c.channel and c.ts
    dms = [kw["channel"] for name, kw in client.calls if name == "chat_postMessage" and "blocks" not in kw]
    assert len(dms) == 1  # the person who missed out


def test_home_view_states(db):
    c = config()
    assert "not on the coffee roster" in str(home_view(db, c, "nobody"))
    add(db, "a", joined=False)
    assert '"join"' in str(home_view(db, c, "a")).replace("'", '"')
    db.update_person("a", FRI, joined=1)
    view = home_view(db, c, "a")
    url = next(e["url"] for b in view["blocks"] if b["type"] == "actions" for e in b["elements"] if "url" in e)
    assert read_token("secret", url.rsplit("/", 1)[1]) == "a"


def test_match_and_preview_blocks(db):
    add(db, "A")
    add(db, "B")
    db.upsert_person("A", "Aïsha & Co", "A@x.org", "fellow", None)
    coffee = Coffee(1, W1, "A", "B", datetime(2026, 12, 10, 10, 30, tzinfo=TZ), "booked")
    text = match_blocks(coffee, db, "G123", "T123")[0]["text"]["text"]
    assert "Thu 10 Dec, 10:30–11:00" in text
    link = text.splitlines()[1]
    assert link.endswith("|Add to my Google Calendar>")
    url = urlsplit(unescape(link[1:].split("|")[0]))
    assert url.netloc == "calendar.google.com"
    assert parse_qs(url.query) == {
        "action": ["TEMPLATE"],
        "text": ["Coffee: Aïsha & Co & B"],
        "dates": ["20261210T083000Z/20261210T090000Z"],
        "stz": [TZ.key],
        "etz": [TZ.key],
        "details": ["https://slack.com/app_redirect?team=T123&channel=G123"],
    }
    client = FakeClient()
    announce_cancel(client, replace(coffee, status="cancelled", channel="G123", ts="1"), "Cancelled.")
    updated = client.calls[0][1]["blocks"][0]["text"]["text"]
    assert "Cancelled" in updated and "calendar.google.com" not in updated
    assert "remove it" in posts(client)[0]["text"]
    blocks = preview_blocks(W1, Proposal(3, [coffee], ["A", "C"]))
    assert "*No match:* <@C>" in blocks[0]["text"]["text"]
    assert "*Fewer than due:* <@A>" in blocks[0]["text"]["text"]
    assert blocks[1]["elements"][0]["value"] == "2026-12-07|3"


def test_handlers_register(db):
    from slack_bolt import App

    from coffee.slack_app import register

    register(App(token="xoxb-test", token_verification_enabled=False), db, config())


def test_failed_messages_are_retried_once(db):
    for s in "abcde":
        add(db, s)
    run.propose(db, config(), W1)
    c = config()
    run.send(db, c, W1)
    notify(FakeClient(fail_posts=2), db, c, W1)
    assert len([x for x in db.coffees(W1, "booked") if not x.ts]) == 2
    retry = FakeClient()
    notify(retry, db, c, W1)
    assert len(posts(retry)) == 2  # the 2 failed match messages; the no-match DM went out first time
    notify(retry, db, c, W1)
    assert len(posts(retry)) == 2  # nothing twice


@pytest.mark.parametrize("error", ["user_not_found", "user_disabled"])
def test_unreachable_participant_cancels_coffee(db, error):
    for s in "ab":
        add(db, s)
    run.propose(db, config(), W1)
    c = config()
    run.send(db, c, W1)
    notify(FakeClient(fail_posts=1, error=error), db, c, W1)
    assert db.coffees(W1, "booked") == [] and len(db.coffees(W1, "cancelled")) == 1


def test_partial_shortfall_gets_no_no_match_dm(db):
    add(db, "a", freq="twice_weekly")
    add(db, "b")
    run.propose(db, config(), W1)
    run.send(db, config(), W1)
    client = FakeClient()
    notify(client, db, config(), W1)
    assert [p for p in posts(client) if "No coffee match" in p["text"]] == []


def test_tick_catches_up_after_downtime(db):
    for s in "ab":
        add(db, s)
    after_noon = FRI + timedelta(hours=2, minutes=5)  # bot was down 10:00-12:05
    tick(FakeClient(), db, config(after_noon))
    assert db.round(W1)["status"] == "proposed"


def test_tick_waits_for_friday(db):
    add(db, "a")
    tick(FakeClient(), db, config(FRI - timedelta(minutes=1)))
    assert db.round(W1) is None


def test_secret_key_required(monkeypatch):
    monkeypatch.setenv("SLACK_BOT_TOKEN", "x")
    monkeypatch.setenv("SLACK_APP_TOKEN", "x")
    monkeypatch.setenv("SECRET_KEY", "")
    with pytest.raises(ValueError, match="SECRET_KEY"):
        Config.from_env()


@pytest.mark.parametrize("error", ["ratelimited", "missing_scope", "unrecognized_slack_error"])
def test_scheduled_delivery_retries_on_the_next_tick(db, error):
    for sid in "ab":
        add(db, sid)
    cfg = config(FRI + timedelta(hours=2))
    run.propose(db, cfg, W1)
    run.send(db, cfg, W1)
    client = FakeClient(fail_posts=1, error=error)

    tick(client, db, cfg)
    assert db.round(W1)["status"] == "sent"
    assert not db.coffees(W1, "booked")[0].ts
    tick(client, db, cfg)
    assert len(posts(client)) == 1
    assert db.coffees(W1, "booked")[0].ts


def test_unannounced_coffee_expires_at_its_start(db):
    for sid in "ab":
        add(db, sid, pattern={(0, 0)})
    run.propose(db, config(), W1)
    (coffee,) = run.send(db, config(), W1)
    client = FakeClient(fail_posts=1, error="missing_scope")

    tick(client, db, config(coffee.start - timedelta(minutes=1)))
    assert db.coffee(coffee.id).status == "booked"
    tick(client, db, config(coffee.start))
    assert db.coffee(coffee.id).status == "cancelled"
    assert posts(client) == []


@pytest.mark.parametrize(
    "error, retried", [("channel_not_found", False), ("ratelimited", True), (TimeoutError(), True)]
)
def test_failed_reminder_does_not_block_the_others(db, error, retried):
    for sid in "abcd":
        add(db, sid)
    run.propose(db, config(), W1)
    first, second = run.send(db, config(), W1)
    start = datetime(2026, 12, 8, 10, 0, tzinfo=TZ)
    for c in (first, second):
        db.update_coffee(c.id, start=start.isoformat(), channel=f"G{c.id}", ts="1")
    client = FakeClient(fail_posts=1, error=error)

    tick(client, db, config(start - timedelta(minutes=10)))
    assert [p["channel"] for p in posts(client)] == [f"G{second.id}"]
    assert db.coffee(first.id).reminded is not retried
    assert db.coffee(second.id).reminded


def test_reminders_still_go_out_when_matching_fails(db, monkeypatch):
    for sid in "ab":
        add(db, sid)
    run.propose(db, config(), W1)
    (c,) = run.send(db, config(), W1)
    fri2 = datetime(2026, 12, 11, 10, 0, tzinfo=TZ)  # W2's preview is due
    db.update_coffee(c.id, start=(fri2 + timedelta(minutes=10)).isoformat(), channel="G1", ts="1")

    def fail(*args, **kwargs):
        raise MatchingFailed("UNKNOWN")

    monkeypatch.setattr(run, "match_week", fail)
    tick(FakeClient(), db, config(fri2))
    assert db.round(W2) is None
    assert db.coffee(c.id).reminded


@pytest.mark.parametrize("fail_match", [True, False], ids=["match-dm", "no-match-dm"])
def test_delivery_timeout_leaves_message_pending_and_reminders_run(db, monkeypatch, fail_match):
    for sid in "abcde":
        add(db, sid)
    run.propose(db, config(), W1)
    match, reminder = run.send(db, config(), W1)
    now = FRI + timedelta(days=4)
    db.update_coffee(match.id, start=(now + timedelta(days=1)).isoformat())
    db.update_coffee(reminder.id, start=(now + timedelta(minutes=10)).isoformat(), channel="G1", ts="1")

    client = FakeClient()
    if fail_match:

        def timeout(**kwargs):
            raise TimeoutError()

        monkeypatch.setattr(client, "conversations_open", timeout)
    else:
        db.update_coffee(match.id, channel="G2", ts="2")
        client = FakeClient(fail_posts=1, error=TimeoutError())

    tick(client, db, config(now))
    assert db.coffee(reminder.id).reminded
    assert bool(db.coffee(match.id).ts) == (not fail_match)
    assert len(db.unnotified(W1)) == (0 if fail_match else 1)

    retry = FakeClient()
    tick(retry, db, config(now + timedelta(minutes=1)))
    assert len(posts(retry)) == 1
    assert db.coffee(match.id).ts and db.unnotified(W1) == []


def test_failed_preview_waits_for_explicit_send(db):
    for sid in "ab":
        add(db, sid)
    tick(FakeClient(fail_posts=1), db, config(FRI))
    cfg = config(FRI + timedelta(days=1))
    client = FakeClient()
    tick(client, db, cfg)
    assert posts(client) == []
    assert db.round(W1)["status"] == "proposed"
    deliver(db, cfg, W1)
    tick(client, db, cfg)
    assert db.coffees(W1, "booked")[0].ts
