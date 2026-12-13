"""Adding calendar events: which calendar, #tags, times, errors, API and assistant."""

import asyncio
import json
from datetime import date
from datetime import time as dtime
from pathlib import Path

import httpx
import pytest
import respx
from home_hub.events import EventError, EventWriter
from home_hub.household import load_household

EXAMPLE = Path(__file__).resolve().parents[1] / "household.example.toml"
DAD_CAL, FAMILY = "calendar.dad_hotmail_calendar", "calendar.family"
TODAY = date(2026, 12, 13)


class FakeHA:
    def __init__(self, writable=(DAD_CAL, FAMILY)):
        self.writable = set(writable)
        self.created = []
        self.state_calls = 0

    async def state(self, entity_id):
        self.state_calls += 1
        return {"attributes": {"supported_features": 7 if entity_id in self.writable else 0}}

    async def create_event(self, data):
        self.created.append(data)


def writer(ha=None, clock=lambda: 0.0):
    return EventWriter(load_household(EXAMPLE), ha or FakeHA(), "America/Los_Angeles",
                       today=lambda: TODAY, clock=clock)


def run(c):
    return asyncio.run(c)


def test_kid_event_goes_on_family_calendar_with_tag_all_day():
    w = writer()
    plan = run(w.plan(title="Gymnastics", day=date(2026, 12, 18), people=("alex",)))
    assert plan.calendar_id == FAMILY and plan.summary == "Gymnastics #alex"
    run(w.create(plan))
    assert w.ha.created == [{"entity_id": FAMILY, "summary": "Gymnastics #alex",
                             "start_date": "2026-12-18", "end_date": "2026-12-19"}]


def test_own_calendar_timed_with_default_hour_and_timezone():
    w = writer()
    plan = run(w.plan(title="Dentist", day=date(2026, 12, 17), people=("dad",),
                      start=dtime(15, 0), location="  Lynnwood   Dental "))
    assert plan.calendar_id == DAD_CAL and plan.summary == "Dentist"  # own calendar: no tag
    data = plan.service_data(w.tz)
    assert data["start_date_time"] == "2026-12-17T15:00:00-08:00"
    assert data["end_date_time"] == "2026-12-17T16:00:00-08:00"
    assert data["location"] == "Lynnwood Dental"
    assert plan.describe(w.h, TODAY) == "“Dentist” for Dad Thu, Dec 17, 3:00 PM–4:00 PM at Lynnwood Dental — on " + plan.calendar_name


def test_read_only_own_calendar_falls_back_to_family_with_tag():
    w = writer(FakeHA(writable=(FAMILY,)))
    plan = run(w.plan(title="Haircut", day=TODAY, people=("dad",)))
    assert plan.calendar_id == FAMILY and plan.summary == "Haircut #dad"


def test_whole_family_needs_no_tags_and_tags_in_title_are_cleaned():
    w = writer()
    plan = run(w.plan(title="Ward party #alex", day=TODAY))
    assert plan.calendar_id == FAMILY and plan.summary == "Ward party" and plan.title == "Ward party"
    two = run(w.plan(title="Recital", day=TODAY, people=("sam", "alex", "sam")))
    assert two.people == ("alex", "sam") and two.summary == "Recital #alex #sam"


def test_late_start_ends_at_midnight_not_tomorrow():
    plan = run(writer().plan(title="Movie", day=TODAY, start=dtime(23, 30)))
    assert plan.end == dtime(23, 59)


@pytest.mark.parametrize(("kw", "msg"), [
    ({"title": "  "}, "name"),
    ({"day": date(2026, 12, 1)}, "passed"),
    ({"start": dtime(15), "end": dtime(14)}, "after the start"),
    ({"end": dtime(14)}, "start time"),
    ({"people": ("grandma",)}, "Unknown"),
])
def test_bad_events_are_refused(kw, msg):
    args = {"title": "X", "day": TODAY, **kw}
    with pytest.raises(EventError, match=msg):
        run(writer().plan(**args))


def test_no_writable_calendar_says_what_to_do_and_caches():
    t = [0.0]
    ha = FakeHA(writable=())
    w = writer(ha, clock=lambda: t[0])
    with pytest.raises(EventError, match="Home Assistant"):
        run(w.plan(title="X", day=TODAY))
    calls = ha.state_calls
    run(w.writable())
    assert ha.state_calls == calls  # cached
    t[0] = 10_000
    ha.writable = {FAMILY}
    assert [c.entity_id for c in run(w.writable())] == [FAMILY]


# ---------------------------------------------------------------------- API

HA = "http://ha.test"


@respx.mock
def test_api_adds_event(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from home_hub import config

    for k, v in {"HOUSEHOLD_FILE": str(EXAMPLE), "HA_URL": HA, "HA_TOKEN": "t",
                 "ANTHROPIC_API_KEY": "", "DB_FILE": str(tmp_path / "hub.sqlite")}.items():
        monkeypatch.setenv(k, v)
    config.get_settings.cache_clear()
    respx.get(f"{HA}/api/states/{FAMILY}").mock(return_value=httpx.Response(
        200, json={"attributes": {"supported_features": 1}}))
    respx.get(f"{HA}/api/states/{DAD_CAL}").mock(return_value=httpx.Response(
        200, json={"attributes": {"supported_features": 0}}))
    made = respx.post(f"{HA}/api/services/calendar/create_event").mock(
        return_value=httpx.Response(200, json=[]))
    from home_hub.main import app

    with TestClient(app) as c:
        assert [x["id"] for x in c.get("/api/calendar/writable").json()["calendars"]] == [FAMILY]
        assert c.get("/api/calendar/target?people=sam").json()["tags"] == "#sam"
        day = c.app.state.chores.today().isoformat()
        r = c.post("/api/calendar/events", json={"title": "Piano", "date": day, "people": ["sam"],
                                                 "start": "16:30", "end": "17:15"})
        assert r.status_code == 201 and r.json()["calendar"] == "Family"
        sent = json.loads(made.calls[0].request.content)
        assert sent["summary"] == "Piano #sam" and sent["start_date_time"].startswith(f"{day}T16:30")
        assert c.post("/api/calendar/events", json={"title": "Piano", "date": day,
                                                    "start": "4pm"}).status_code == 422
