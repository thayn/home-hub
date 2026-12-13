"""Routes for adding calendar events. Like lists, no parent session needed."""

from __future__ import annotations

from datetime import date

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .events import EventError, EventWriter, parse_time

router = APIRouter(prefix="/api/calendar", tags=["calendar"])


class NewEvent(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    date: date
    people: list[str] = Field(default_factory=list, max_length=12)
    start: str | None = None  # "15:30"; none = all day
    end: str | None = None
    location: str = Field(default="", max_length=120)
    calendar: str | None = None  # override the automatic choice


def _writer(request: Request) -> EventWriter:
    return request.app.state.events


@router.get("/writable")
async def writable(request: Request) -> dict:
    return {"calendars": [{"id": c.entity_id, "name": c.name, "covers": list(c.covers)}
                          for c in await _writer(request).writable()]}


@router.get("/target")
async def target(request: Request, people: str = Query(default="")) -> dict:
    """Which calendar an event for these people would go on (for the form's hint)."""
    ids = tuple(p for p in people.split(",") if p)
    try:
        cal, tags = await _writer(request).choose(ids)
    except EventError as exc:
        return {"calendar": None, "error": str(exc)}
    return {"calendar": {"id": cal.entity_id, "name": cal.name}, "tags": tags}


@router.post("/events", status_code=201)
async def add_event(body: NewEvent, request: Request) -> dict:
    w = _writer(request)
    try:
        plan = await w.plan(title=body.title, day=body.date, people=tuple(body.people),
                            start=parse_time(body.start), end=parse_time(body.end),
                            location=body.location, calendar_id=body.calendar)
        return await w.create(plan)
    except EventError as exc:
        raise HTTPException(422, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Home Assistant couldn't add it: {exc}") from exc
