from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient
from home_hub import config

HA = "http://ha.test:8123"
EXAMPLE = Path(__file__).resolve().parents[1] / "household.example.toml"
CAL = "calendar.dad_hotmail_calendar"


def make_client(monkeypatch) -> TestClient:
    monkeypatch.setenv("HA_URL", HA)
    monkeypatch.setenv("HA_TOKEN", "test-token")
    monkeypatch.setenv("HOUSEHOLD_FILE", str(EXAMPLE))
    config.get_settings.cache_clear()
    from home_hub.main import app

    return TestClient(app)


@respx.mock
def test_health_reports_ha(monkeypatch):
    respx.get(f"{HA}/api/").mock(return_value=httpx.Response(200, json={"message": "API running."}))
    with make_client(monkeypatch) as c:
        assert c.get("/api/health").json() == {"ok": True, "home_assistant": True}


def test_household_lists_people(monkeypatch):
    with make_client(monkeypatch) as c:
        body = c.get("/api/household").json()
    assert body["family_name"] == "Example"
    assert [p["id"] for p in body["people"]] == ["dad", "mom", "alex", "sam"]
    assert body["people"][0]["color"] == "#2563EB"


@respx.mock
def test_agenda_shape(monkeypatch):
    respx.get(url__regex=rf"{HA}/api/calendars/.*").mock(
        return_value=httpx.Response(
            200,
            json=[{"summary": "Dinner #all", "start": {"date": "2099-01-01"},
                   "end": {"date": "2099-01-02"}}],
        )
    )
    with make_client(monkeypatch) as c:
        body = c.get("/api/agenda?days=3").json()
    assert len(body["days"]) == 3
    assert all("events" in d for d in body["days"])


@respx.mock
def test_agenda_502_only_when_every_calendar_fails(monkeypatch):
    respx.get(url__regex=rf"{HA}/api/calendars/.*").mock(return_value=httpx.Response(401))
    with make_client(monkeypatch) as c:
        assert c.get("/api/agenda").status_code == 502


@respx.mock
def test_one_failing_calendar_does_not_hide_the_others(monkeypatch):
    from home_hub.household import load_household

    cals = list(load_household(EXAMPLE).calendars.values())
    assert len(cals) >= 2, "example household needs two calendars for this test"
    bad, good = cals[0], cals[1]
    respx.get(f"{HA}/api/calendars/{bad.entity_id}").mock(return_value=httpx.Response(401))
    respx.get(f"{HA}/api/calendars/{good.entity_id}").mock(return_value=httpx.Response(
        200, json=[{"summary": "Soccer #all", "start": {"date": "2099-01-01"}, "end": {"date": "2099-01-02"}}]))
    for other in cals[2:]:
        respx.get(f"{HA}/api/calendars/{other.entity_id}").mock(return_value=httpx.Response(200, json=[]))
    with make_client(monkeypatch) as c:
        r = c.get("/api/agenda?start=2099-01-01&days=1")
    assert r.status_code == 200
    body = r.json()
    assert [m["name"] for m in body["unavailable"]] == [bad.name]
    assert [e["title"] for e in body["days"][0]["events"]] == ["Soccer"]


def test_ui_is_served(monkeypatch):
    with make_client(monkeypatch) as c:
        r = c.get("/")
    assert r.status_code == 200
    assert "Home hub" in r.text


@respx.mock
def test_agenda_from_a_given_start_day(monkeypatch):
    respx.get(url__regex=rf"{HA}/api/calendars/calendar\.family.*").mock(
        return_value=httpx.Response(200, json=[]))
    route = respx.get(f"{HA}/api/calendars/{CAL}").mock(
        return_value=httpx.Response(200, json=[
            {"summary": "Recital #sam", "start": {"dateTime": "2027-01-15T18:00:00-08:00"},
             "end": {"dateTime": "2027-01-15T19:00:00-08:00"}}]))
    with make_client(monkeypatch) as c:
        body = c.get("/api/agenda?start=2027-01-01&days=42").json()
        assert c.get("/api/agenda?start=2027-01-01&days=43").status_code == 422
    assert len(body["days"]) == 42 and body["days"][0]["date"] == "2027-01-01"
    day15 = next(d for d in body["days"] if d["date"] == "2027-01-15")
    assert [e["title"] for e in day15["events"]] == ["Recital"]
    sent = route.calls[0].request.url.params
    assert sent["start"].startswith("2027-01-01T00:00:00") and sent["end"].startswith("2027-02-12")


def test_pages_are_never_served_stale(monkeypatch):
    with make_client(monkeypatch) as c:
        for path in ("/", "/common.js", "/common.css", "/recipes.html"):
            r = c.get(path)
            assert r.status_code == 200 and r.headers["cache-control"] == "no-cache", path
        etag = c.get("/common.js").headers["etag"]
        again = c.get("/common.js", headers={"if-none-match": etag})
        assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"
