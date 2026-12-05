"""FastAPI app: serves the kitchen UI and a small JSON API."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles

from . import chores
from .agenda import build_agenda
from .auth import ParentLock
from .auth_api import router as auth_router
from .chores_api import now_in
from .chores_api import router as chores_router
from .config import get_settings
from .ha import HomeAssistant
from .household import load_household

WEB_DIR = Path(__file__).resolve().parents[2] / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    app.state.household = load_household(s.household_file)
    app.state.ha = HomeAssistant(s.ha_url, s.ha_token)
    h = app.state.household
    roster = chores.Roster(
        kids=tuple(p.id for p in h.people.values() if p.role == "child"),
        parents=tuple(p.id for p in h.people.values() if p.role == "parent"),
    )
    if s.db_file != ":memory:":
        Path(s.db_file).parent.mkdir(parents=True, exist_ok=True)
    conn = chores.connect(s.db_file)
    app.state.chores = chores.ChoreEngine(conn, roster, now=now_in(s.tz))
    app.state.lock = ParentLock(conn, roster.parents)
    yield
    await app.state.ha.close()


app = FastAPI(title="home-hub", lifespan=lifespan)
app.include_router(chores_router)
app.include_router(auth_router)


@app.get("/api/health")
async def health() -> dict:
    try:
        ha_ok = await app.state.ha.ping()
    except httpx.HTTPError:
        ha_ok = False
    return {"ok": True, "home_assistant": ha_ok}


@app.get("/api/household")
async def household() -> dict:
    h = app.state.household
    return {
        "family_name": h.family_name,
        "people": [
            {"id": p.id, "name": p.name, "role": p.role, "color": p.color}
            for p in h.people.values()
        ],
    }


@app.get("/api/agenda")
async def agenda(days: int = Query(4, ge=1, le=14)) -> dict:
    s = get_settings()
    h = app.state.household
    tz = ZoneInfo(s.tz)
    start = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=days)
    raw: dict[str, list[dict]] = {}
    for cal_id in h.calendars:
        try:
            raw[cal_id] = await app.state.ha.events(cal_id, start, end)
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"Home Assistant error for {cal_id}: {exc}") from exc
    return {"days": build_agenda(raw, h, start.date(), days, tz)}


# UI last so /api routes win.
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
