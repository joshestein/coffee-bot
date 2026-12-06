import json
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from coffee import run
from coffee.schedule import TZ
from coffee.tokens import make_token
from coffee.web import create_app
from tests.test_run import FRI, W1, add, config, db  # noqa: F401 (db fixture)
from tests.test_slack import FakeClient, posts


@pytest.fixture
def slack():
    return FakeClient()


@pytest.fixture
def web(db, slack):
    return TestClient(create_app(db, config(), slack))


def url(user):
    return f"/a/{make_token('secret', user)}"


def page_data(resp):
    raw = resp.text.split('<script id="data" type="application/json">')[1].split("</script>")[0]
    return json.loads(raw)


def test_page_shows_saved_availability(db, web):
    add(db, "a", pattern={(0, 0), (4, 17)})
    resp = web.get(url("a"))
    assert resp.status_code == 200
    assert resp.headers["referrer-policy"] == "no-referrer"
    data = page_data(resp)
    assert data["pattern"] == [[0, 0], [4, 17]] and data["name"] == "A"


def test_bad_or_unknown_token_shows_expired(db, web):
    assert page_data(web.get("/a/nonsense"))["error"] == "expired"
    assert web.get(url("not-on-roster")).status_code == 401
    assert web.post("/a/nonsense", json={}).status_code == 401


def test_save(db, web, slack):
    add(db, "a", pattern=set())
    resp = web.post(url("a"), json={"pattern": [[1, 2], [1, 3]], "away": ["2026-12-15"]})
    assert resp.json() == {"ok": True, "cancelled": 0}
    assert db.availability("a") == ({(1, 2), (1, 3)}, {date(2026, 12, 15)})
    assert any(name == "views_publish" for name, _ in slack.calls)  # Home tab refreshed


@pytest.mark.parametrize("body", [
    {"pattern": [[5, 0]]},           # Saturday
    {"pattern": [[0, 18]]},          # 18:00
    {"pattern": "nope"},
    {"away": ["not-a-date"]},
    [1, 2],
])
def test_rejects_bad_input(db, web, body):
    add(db, "a")
    assert web.post(url("a"), json=body).status_code == 400


def test_clash_needs_confirmation_then_cancels(db, web, slack):
    add(db, "a", pattern={(0, 0)})
    add(db, "b", pattern={(0, 0)})
    run.propose(db, config(), W1)
    (c,) = run.send(db, config(), W1)
    db.update_coffee(c.id, channel="G1", ts="1")

    resp = web.post(url("a"), json={"pattern": [[1, 0]]})  # Monday 09:00 no longer free
    assert resp.status_code == 409
    (clash,) = resp.json()["clashes"]
    assert clash["id"] == c.id and clash["with"] == "B"
    assert db.availability("a")[0] == {(0, 0)}  # nothing saved yet

    resp = web.post(url("a"), json={"pattern": [[1, 0]], "cancel": [c.id]})
    assert resp.json() == {"ok": True, "cancelled": 1}
    assert db.coffee(c.id).status == "cancelled"
    assert "no longer free" in posts(slack)[-1]["text"]


def test_away_day_clashes_too(db, web):
    add(db, "a", pattern={(0, 0)})
    add(db, "b", pattern={(0, 0)})
    run.propose(db, config(), W1)
    run.send(db, config(), W1)
    resp = web.post(url("a"), json={"pattern": [[0, 0]], "away": [W1.isoformat()]})
    assert resp.status_code == 409


def test_healthz(web):
    assert web.get("/healthz").json() == {"ok": True}
