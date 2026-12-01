from datetime import date
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from home_hub.agenda import build_agenda
from home_hub.household import load_household

EXAMPLE = Path(__file__).resolve().parents[1] / "household.example.toml"
TZ = ZoneInfo("America/Los_Angeles")
FAMILY_CAL = "calendar.family"
DAD_CAL = "calendar.dad_hotmail_calendar"


@pytest.fixture
def hh(tmp_path):
    text = EXAMPLE.read_text() + (
        '\n[[calendars]]\nentity_id = "calendar.family"\nname = "Family"\n'
        'covers = ["all"]\n'
        '\n[[calendars]]\nentity_id = "calendar.secret"\ncovers = ["mom"]\nvisibility = "private"\n'
        '\n[[calendars]]\nentity_id = "calendar.work"\ncovers = ["dad"]\nvisibility = "busy-only"\n'
    )
    p = tmp_path / "household.toml"
    p.write_text(text)
    return load_household(p)


def test_hashtags_people_and_groups(hh):
    assert hh.tags_in("Dentist #SAM #mom") == ("mom", "sam")
    assert hh.tags_in("Game night", "#kids") == ("alex", "sam")
    assert hh.tags_in("Vacation #all") == ("dad", "mom", "alex", "sam")


def test_unknown_hashtags_ignored_and_kept(hh):
    assert hh.tags_in("Fundraiser #givingtuesday") == ()
    assert hh.strip_tags("Fundraiser #givingtuesday #dad") == "Fundraiser #givingtuesday"


def test_hash_inside_word_is_not_a_tag(hh):
    assert hh.tags_in("Room C#sam") == ()


def test_attribution_order(hh):
    # Hashtag wins over calendar coverage.
    assert hh.attribute(DAD_CAL, "Lunch #mom", "") == (("mom",), "hashtag")
    # Single-person calendar attributes untagged events.
    assert hh.attribute(DAD_CAL, "Standup", "") == (("dad",), "calendar")
    # Shared calendar, untagged = family-wide.
    assert hh.attribute(FAMILY_CAL, "Thanksgiving", "") == ((), "family")


def test_bad_group_member_rejected(tmp_path):
    p = tmp_path / "h.toml"
    p.write_text('[[people]]\nid="a"\nname="A"\ncolor="#000"\n[groups]\nkids=["zed"]\n')
    with pytest.raises(ValueError, match="unknown people"):
        load_household(p)


def ev(summary, start, end=None, **kw):
    return {"summary": summary, "start": start, "end": end or start, **kw}


def test_agenda_buckets_sorts_and_strips(hh):
    raw = {
        FAMILY_CAL: [
            ev("Soccer #alex", {"dateTime": "2026-12-01T16:30:00-08:00"}),
            ev("No school #kids", {"date": "2026-12-01"}, {"date": "2026-12-03"}),
            ev("Piano #sam", {"dateTime": "2026-12-02T15:30:00-08:00"}),
        ],
        DAD_CAL: [ev("Standup", {"dateTime": "2026-12-01T09:00:00-08:00"})],
    }
    days = build_agenda(raw, hh, date(2026, 12, 1), 3, TZ)
    assert [d["date"] for d in days] == ["2026-12-01", "2026-12-02", "2026-12-03"]
    d0 = days[0]["events"]
    assert [e["title"] for e in d0] == ["No school", "Standup", "Soccer"]
    assert d0[0]["people"] == ["alex", "sam"] and d0[0]["all_day"]
    assert d0[1]["people"] == ["dad"] and d0[1]["source"] == "calendar"
    # All-day event spans its (exclusive) end date.
    assert [e["title"] for e in days[1]["events"]] == ["No school", "Piano"]
    assert days[2]["events"] == []


def test_agenda_uses_local_date(hh):
    # 11pm Pacific on Dec 1 is Dec 2 in UTC: must land on Dec 1.
    raw = {FAMILY_CAL: [ev("Late #dad", {"dateTime": "2026-12-02T07:00:00+00:00"})]}
    days = build_agenda(raw, hh, date(2026, 12, 1), 2, TZ)
    assert [e["title"] for e in days[0]["events"]] == ["Late"]


def test_private_hidden_busy_only_masked(hh):
    raw = {
        "calendar.secret": [ev("Surprise party plans", {"dateTime": "2026-12-01T10:00:00-08:00"})],
        "calendar.work": [
            ev("Board review", {"dateTime": "2026-12-01T11:00:00-08:00"}, location="HQ")
        ],
    }
    events = build_agenda(raw, hh, date(2026, 12, 1), 1, TZ)[0]["events"]
    assert [e["title"] for e in events] == ["Busy"]
    assert events[0]["location"] == ""


def test_covers_accepts_groups(hh):
    assert hh.calendars[FAMILY_CAL].covers == ("dad", "mom", "alex", "sam")
