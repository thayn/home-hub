"""Turn raw HA calendar events into a per-day agenda with attribution."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .household import Household


def _local_day(value: dict, tz: ZoneInfo) -> tuple[date, bool]:
    """HA gives {"dateTime": iso} for timed events, {"date": "YYYY-MM-DD"} for all-day."""
    if "date" in value and "dateTime" not in value:
        return date.fromisoformat(value["date"]), True
    return datetime.fromisoformat(value["dateTime"]).astimezone(tz).date(), False


def build_agenda(
    raw: dict[str, list[dict]], household: Household, first_day: date, days: int, tz: ZoneInfo
) -> list[dict]:
    """raw maps calendar entity id -> HA events. Returns `days` day buckets."""
    buckets: dict[date, list[dict]] = {first_day + timedelta(d): [] for d in range(days)}
    for cal_id, events in raw.items():
        cal = household.calendars.get(cal_id)
        if cal and cal.visibility in ("private",):
            continue
        for e in events:
            start, all_day = _local_day(e.get("start", {}), tz)
            title_raw = e.get("summary", "") or ""
            desc = e.get("description") or ""
            people, source = household.attribute(cal_id, title_raw, desc)
            busy_only = bool(cal and cal.visibility == "busy-only")
            item = {
                "calendar": cal_id,
                "title": "Busy" if busy_only else household.strip_tags(title_raw),
                "start": e["start"].get("dateTime") or e["start"].get("date"),
                "end": (e.get("end") or {}).get("dateTime") or (e.get("end") or {}).get("date"),
                "all_day": all_day,
                "people": list(people),
                "source": source,
                "location": "" if busy_only else (e.get("location") or ""),
            }
            if all_day:
                # All-day end date is exclusive; show on every day it spans.
                end = date.fromisoformat(item["end"]) if item["end"] else start + timedelta(1)
                d = start
                while d < end:
                    if d in buckets:
                        buckets[d].append(item)
                    d += timedelta(1)
            elif start in buckets:
                buckets[start].append(item)
    return [
        {
            "date": d.isoformat(),
            "events": sorted(evs, key=lambda x: (not x["all_day"], x["start"])),
        }
        for d, evs in buckets.items()
    ]
