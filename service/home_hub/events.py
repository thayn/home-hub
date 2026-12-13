"""Adding calendar events, through Home Assistant's calendar.create_event.

Plain rules decide where an event goes, so the screen and the assistant always agree:
- only calendars Home Assistant can write to (it says so per calendar) and that
  aren't private;
- one person with their own writable calendar → that calendar;
- otherwise the broadest writable calendar covering everyone involved (the family
  calendar), with each person's #tag added to the title — the same tags the hub
  already reads to show whose event it is.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from datetime import time as dtime
from zoneinfo import ZoneInfo

from .household import Calendar, Household

log = logging.getLogger("home_hub")

CREATE_EVENT = 1  # Home Assistant CalendarEntityFeature.CREATE_EVENT
WRITABLE_TTL = 600  # seconds to trust what HA said about which calendars take events
DEFAULT_LENGTH = timedelta(hours=1)


class EventError(Exception):
    """Safe to show on the panel."""


@dataclass
class EventPlan:
    calendar_id: str
    calendar_name: str
    title: str  # as shown on the hub
    summary: str  # as written to the calendar (with #tags)
    people: tuple[str, ...]
    day: date
    start: dtime | None  # None = all day
    end: dtime | None
    location: str = ""

    def service_data(self, tz: ZoneInfo) -> dict:
        d: dict = {"entity_id": self.calendar_id, "summary": self.summary}
        if self.start is None:
            d.update(start_date=self.day.isoformat(),
                     end_date=(self.day + timedelta(days=1)).isoformat())  # end is exclusive
        else:
            d.update(start_date_time=datetime.combine(self.day, self.start, tz).isoformat(),
                     end_date_time=datetime.combine(self.day, self.end, tz).isoformat())
        if self.location:
            d["location"] = self.location
        return d

    def describe(self, h: Household, today: date) -> str:
        who = ""
        if self.people and len(self.people) < len(h.people):
            names = [h.people[p].name for p in self.people]
            who = " for " + (" and ".join(names) if len(names) <= 2
                             else ", ".join(names[:-1]) + " and " + names[-1])
        when = ("today" if self.day == today else "tomorrow" if self.day == today + timedelta(1)
                else f"{self.day:%a}, {self.day:%b} {self.day.day}")
        if self.start is not None:
            when += f", {_clock(self.start)}–{_clock(self.end)}"
        where = f" at {self.location}" if self.location else ""
        return f"“{self.title}”{who} {when}{where} — on {self.calendar_name}"


def _clock(t: dtime) -> str:
    h = t.hour % 12 or 12
    return f"{h}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def parse_time(value: str | None) -> dtime | None:
    if not value:
        return None
    try:
        return dtime.fromisoformat(value.strip())
    except ValueError as exc:
        raise EventError("Give times like 15:30.") from exc


class EventWriter:
    def __init__(self, household: Household, ha, tz: str,
                 today: Callable[[], date], clock: Callable[[], float] = time.monotonic):
        self.h = household
        self.ha = ha
        self.tz = ZoneInfo(tz)
        self.today = today
        self.clock = clock
        self._writable: tuple[float, set[str]] | None = None

    async def writable(self) -> list[Calendar]:
        """Calendars Home Assistant can add events to (cached for a few minutes)."""
        if self._writable is None or self.clock() - self._writable[0] > WRITABLE_TTL:
            ok: set[str] = set()
            for cal in self.h.calendars.values():
                if cal.visibility == "private":
                    continue
                try:
                    st = await self.ha.state(cal.entity_id)
                except Exception as exc:  # noqa: BLE001 - an unreachable calendar just isn't offered
                    log.warning("can't check whether %s takes events: %s", cal.entity_id, exc)
                    continue
                if int(st.get("attributes", {}).get("supported_features") or 0) & CREATE_EVENT:
                    ok.add(cal.entity_id)
            self._writable = (self.clock(), ok)
        return [c for c in self.h.calendars.values() if c.entity_id in self._writable[1]]

    async def choose(self, people: tuple[str, ...], calendar_id: str | None = None) -> tuple[Calendar, str]:
        """(calendar, tags to add to the title) for an event about these people."""
        cands = await self.writable()
        if not cands:
            raise EventError("None of the calendars take new events yet — turn on editing for "
                             "one in Home Assistant.")
        if calendar_id:
            cal = next((c for c in cands if c.entity_id == calendar_id), None)
            if cal is None:
                raise EventError("That calendar can't take new events.")
        else:
            own = [c for c in cands if len(people) == 1 and c.covers == people]
            sel = set(people or self.h.people)
            shared = sorted((c for c in cands if sel <= set(c.covers)),
                            key=lambda c: (c.visibility != "family", -len(c.covers)))
            cal = (own or shared or sorted(cands, key=lambda c: -len(c.covers)))[0]
        needs_tags = people and set(people) != set(cal.covers)
        return cal, " ".join(f"#{p}" for p in people) if needs_tags else ""

    async def plan(self, *, title: str, day: date, people: tuple[str, ...] = (),
                   start: dtime | None = None, end: dtime | None = None,
                   location: str = "", calendar_id: str | None = None) -> EventPlan:
        title = " ".join(self.h.strip_tags(title or "").split())[:120]
        if not title:
            raise EventError("Give the event a name.")
        unknown = [p for p in people if p not in self.h.people]
        if unknown:
            raise EventError(f"Unknown person: {', '.join(unknown)}.")
        people = tuple(p for p in self.h.people if p in people)  # roster order, no repeats
        if day < self.today():
            raise EventError("That day has passed.")
        if start is None and end is not None:
            raise EventError("Give a start time too, or make it all day.")
        if start is not None:
            if end is None:  # an hour by default, but not past midnight
                later = datetime.combine(day, start) + DEFAULT_LENGTH
                end = later.time() if later.date() == day else dtime(23, 59)
            if end <= start:
                raise EventError("The end time has to be after the start.")
        cal, tags = await self.choose(people, calendar_id)
        return EventPlan(cal.entity_id, cal.name, title, f"{title} {tags}".strip(), people, day,
                         start, end, " ".join((location or "").split())[:120])

    async def create(self, plan: EventPlan) -> dict:
        await self.ha.create_event(plan.service_data(self.tz))
        return {"ok": True, "calendar": plan.calendar_name, "title": plan.title,
                "summary": plan.describe(self.h, self.today())}
