import httpx
import respx
from fastapi.testclient import TestClient
from home_hub import config

HA = "http://ha.test:8123"


def make_client(monkeypatch) -> TestClient:
    monkeypatch.setenv("HA_URL", HA)
    monkeypatch.setenv("HA_TOKEN", "test-token")
    monkeypatch.setenv("HA_CALENDARS", "calendar.family")
    config.get_settings.cache_clear()
    from home_hub.main import app

    return TestClient(app)


@respx.mock
def test_health_reports_ha(monkeypatch):
    respx.get(f"{HA}/api/").mock(return_value=httpx.Response(200, json={"message": "API running."}))
    with make_client(monkeypatch) as c:
        assert c.get("/api/health").json() == {"ok": True, "home_assistant": True}


@respx.mock
def test_today_sorts_all_day_first(monkeypatch):
    respx.get(f"{HA}/api/calendars/calendar.family").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"summary": "Soccer #oakley", "start": {"dateTime": "2026-11-30T16:30:00-08:00"},
                 "end": {"dateTime": "2026-11-30T17:45:00-08:00"}},
                {"summary": "No school", "start": {"date": "2026-11-30"},
                 "end": {"date": "2026-12-01"}},
            ],
        )
    )
    with make_client(monkeypatch) as c:
        events = c.get("/api/today").json()["events"]
    assert [e["title"] for e in events] == ["No school", "Soccer #oakley"]
    assert events[0]["all_day"] is True


def test_ui_is_served(monkeypatch):
    with make_client(monkeypatch) as c:
        r = c.get("/")
    assert r.status_code == 200
    assert "Home hub" in r.text
