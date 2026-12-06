import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from coffee import run
from coffee.tokens import make_token
from coffee.web import create_app
from tests.test_run import W1, W2, add, config
from tests.test_slack import FakeClient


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
    add(db, "a", pattern={(0, 0), (4, 17)}, freq="twice_weekly")
    resp = web.get(url("a"))
    assert resp.status_code == 200
    assert resp.headers["referrer-policy"] == "no-referrer"
    data = page_data(resp)
    assert data["frequencyLabel"] == "2 coffees per week"
    assert data["pattern"] == [[0, 0], [4, 17]]


def test_bad_or_unknown_token_shows_expired(db, web):
    assert page_data(web.get("/a/nonsense"))["error"] == "expired"
    assert web.get(url("not-on-roster")).status_code == 401
    assert web.post("/a/nonsense", json={}).status_code == 401


def test_save(db, web, slack):
    add(db, "a", pattern=set())
    resp = web.post(url("a"), json={"pattern": [[1, 2], [1, 3]], "away": ["2026-12-15"]})
    assert resp.json() == {"ok": True, "conflicts": []}
    assert db.availability("a") == ({(1, 2), (1, 3)}, {date(2026, 12, 15)})
    assert any(name == "views_publish" for name, _ in slack.calls)  # Home tab refreshed


@pytest.mark.parametrize(
    "body",
    [
        {"pattern": [[5, 0]]},  # Saturday
        {"pattern": [[0, 18]]},  # 18:00
        {"pattern": "nope"},
        {"away": ["not-a-date"]},
        [1, 2],
    ],
)
def test_rejects_bad_input(db, web, body):
    add(db, "a")
    assert web.post(url("a"), json=body).status_code == 400


@pytest.mark.parametrize(
    ("user", "status", "error"),
    [
        ("a", 400, "Couldn't read that. Reload the page and try again."),
        ("unknown", 401, "This link has expired. Type /coffee in Slack for a new one."),
    ],
)
def test_malformed_json(db, web, user, status, error):
    add(db, "a")
    resp = web.post(url(user), content="{", headers={"Content-Type": "application/json"})
    assert resp.status_code == status
    assert resp.json() == {"error": error}
    assert resp.headers["cache-control"] == "no-store"
    assert resp.headers["referrer-policy"] == "no-referrer"


@pytest.mark.parametrize("away_day", [False, True])
def test_save_reports_conflicting_bookings_without_changing_them(db, web, slack, away_day):
    for user in ("a", "b"):
        add(db, user, pattern={(0, 0)})
    for week in (W1, W2):
        run.propose(db, config(), week)
        run.send(db, config(), week)
    bookings = db.coffees(status="booked")
    body = {"pattern": [[0, 0]], "away": [W1.isoformat()]} if away_day else {"pattern": [[1, 0]]}
    # A page opened before the update may still submit the old cancel field.
    body["cancel"] = [coffee.id for coffee in bookings]
    resp = web.post(url("a"), json=body)
    assert resp.status_code == 200
    expected = ["Mon 7 Dec, 09:00–09:30"]
    if not away_day:
        expected.append("Mon 14 Dec, 09:00–09:30")
    assert resp.json() == {"ok": True, "conflicts": expected}
    assert db.availability("a") == (({(0, 0)}, {W1}) if away_day else ({(1, 0)}, set()))
    assert db.coffees(status="booked") == bookings
    assert all(name == "views_publish" for name, _ in slack.calls)


def test_healthz(web):
    assert web.get("/healthz").json() == {"ok": True}
