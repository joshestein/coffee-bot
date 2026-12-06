from datetime import datetime

from coffee import run
from coffee.run import Proposal
from coffee.schedule import TZ
from coffee.slack_app import deliver, home_view, match_blocks, preview_blocks
from coffee.tokens import read_token
from tests.test_run import ALL, FRI, W1, add, config, db  # noqa: F401 (db fixture)


class FakeClient:
    def __init__(self):
        self.calls = []

    def _record(self, name, **kw):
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


def test_partial_shortfall_gets_no_no_match_dm(db):
    add(db, "a", freq="twice_weekly")
    add(db, "b")
    run.propose(db, config(), W1)
    client = FakeClient()
    deliver(client, db, config(), W1)
    assert [p for p in posts(client) if "No coffee match" in p["text"]] == []
