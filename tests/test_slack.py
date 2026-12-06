from datetime import datetime, timedelta

import pytest
from slack_sdk.errors import SlackApiError

from coffee import run
from coffee.config import Config
from coffee.run import Proposal
from coffee.schedule import TZ
from coffee.slack_app import deliver, home_view, match_blocks, notify, preview_blocks, tick
from coffee.tokens import read_token
from tests.test_run import ALL, FRI, W1, add, config, db  # noqa: F401 (db fixture)


class FakeClient:
    def __init__(self, fail_posts: int = 0, error: str = "ratelimited"):
        self.calls = []
        self.fail_posts = fail_posts  # fail this many chat_postMessage calls first
        self.error = error

    def _record(self, name, **kw):
        if name == "chat_postMessage" and self.fail_posts:
            self.fail_posts -= 1
            raise SlackApiError("boom", {"ok": False, "error": self.error})
        self.calls.append((name, kw))
        return {"channel": {"id": "G" + kw.get("users", "").replace(",", "")}, "ts": str(len(self.calls))}

    def __getattr__(self, name):
        return lambda **kw: self._record(name, **kw)


def posts(client):
    return [kw for name, kw in client.calls if name == "chat_postMessage"]


def test_deliver_posts_group_dms_and_no_match(db):
    for s in "abc":
        add(db, s)
    run.propose(db, config(), W1)
    client = FakeClient()
    assert deliver(client, db, config(), W1) == "Sent 1 coffees for the week of Mon 7 Dec."
    opened = [kw["users"] for name, kw in client.calls if name == "conversations_open"]
    assert len(opened) == 1
    (c,) = db.coffees(W1, "booked")
    assert c["channel"] and c["ts"]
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


def test_match_and_preview_blocks():
    coffee = {"id": 1, "a": "A", "b": "B", "status": "booked",
              "start": datetime(2026, 12, 10, 10, 30, tzinfo=TZ).isoformat()}
    text = match_blocks(coffee)[0]["text"]["text"]
    assert "Thu 10 Dec, 10:30–11:00" in text
    assert "Cancelled" in match_blocks({**coffee, "status": "cancelled"})[0]["text"]["text"]
    blocks = preview_blocks(W1, Proposal(3, False, [coffee], ["A", "C"]))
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
    text = deliver(FakeClient(fail_posts=2), db, c, W1)
    assert "2 Slack message(s) failed" in text
    assert len([x for x in db.coffees(W1, "booked") if not x["ts"]]) == 2
    retry = FakeClient()
    assert notify(retry, db, c, W1) == 0
    assert len(posts(retry)) == 2  # the 2 failed match messages; the no-match DM went out first time
    assert notify(retry, db, c, W1) == 0 and len(posts(retry)) == 2  # nothing twice


def test_permanent_failure_cancels_instead_of_retrying(db):
    for s in "ab":
        add(db, s)
    run.propose(db, config(), W1)
    c = config()
    assert "failed" not in deliver(FakeClient(fail_posts=1, error="user_not_found"), db, c, W1)
    assert db.coffees(W1, "booked") == [] and len(db.coffees(W1, "cancelled")) == 1


def test_partial_shortfall_gets_no_no_match_dm(db):
    add(db, "a", freq="twice_weekly")
    add(db, "b")
    run.propose(db, config(), W1)
    client = FakeClient()
    deliver(client, db, config(), W1)
    assert [p for p in posts(client) if "No coffee match" in p["text"]] == []


@pytest.mark.parametrize("held", [False, True])
def test_tick_catches_up_after_downtime(db, held):
    for s in "ab":
        add(db, s)
    after_noon = FRI + timedelta(hours=2, minutes=5)  # bot was down 10:00-12:05
    if held:
        run.propose(db, config(), W1)
        run.hold(db, config(), W1)
    tick(FakeClient(), db, config(after_noon))
    assert db.round(W1)["status"] == ("held" if held else "sent")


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


def test_scheduled_delivery_retries_on_the_next_tick(db):
    for sid in "ab":
        add(db, sid)
    cfg = config(FRI + timedelta(hours=2))
    run.propose(db, cfg, W1)
    client = FakeClient(fail_posts=1)

    tick(client, db, cfg)
    assert db.round(W1)["status"] == "sent"
    assert not db.coffees(W1, "booked")[0]["ts"]
    tick(client, db, cfg)
    assert len(posts(client)) == 1
    assert db.coffees(W1, "booked")[0]["ts"]
