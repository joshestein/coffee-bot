from datetime import datetime

from coffee import run
from coffee.config import Config
from coffee.schedule import TZ
from coffee.slack_app import deliver, home_view, match_blocks, preview_blocks
from coffee.tokens import read_token
from tests.test_run import ALL, FRI, W1, WEEKS, add, db  # noqa: F401 (db fixture)


class FakeClient:
    def __init__(self):
        self.calls = []

    def _record(self, name, **kw):
        self.calls.append((name, kw))
        return {"channel": {"id": "G" + kw.get("users", "").replace(",", "")}, "ts": str(len(self.calls))}

    def __getattr__(self, name):
        return lambda **kw: self._record(name, **kw)


def cfg(tmp_path):
    return Config("xoxb", "xapp", "secret", "https://coffee.test", str(tmp_path / "t.db"),
                  frozenset({"admin"}), WEEKS[0], WEEKS[-1], frozenset(), fixed_now=FRI)


def test_deliver_posts_group_dms_and_no_match(db, tmp_path):
    for s in "abc":
        add(db, s)
    run.propose(db, W1, WEEKS, FRI)
    client = FakeClient()
    assert deliver(client, db, cfg(tmp_path), W1) == 1
    opened = [kw["users"] for name, kw in client.calls if name == "conversations_open"]
    assert len(opened) == 1
    (c,) = db.coffees(W1, "booked")
    assert c["channel"] and c["ts"]
    dms = [kw["channel"] for name, kw in client.calls if name == "chat_postMessage" and "blocks" not in kw]
    assert len(dms) == 1  # the person who missed out


def test_home_view_states(db, tmp_path):
    c = cfg(tmp_path)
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
    assert "<@C>" in preview_blocks(W1, [coffee], ["C"])[0]["text"]["text"]


def test_handlers_register(db, tmp_path):
    from slack_bolt import App

    from coffee.slack_app import register

    register(App(token="xoxb-test", token_verification_enabled=False), db, cfg(tmp_path))
