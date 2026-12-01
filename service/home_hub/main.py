"""FastAPI app: serves the kitchen UI and a small JSON API."""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from .config import get_settings
from .ha import HomeAssistant

WEB_DIR = Path(__file__).resolve().parents[2] / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    app.state.ha = HomeAssistant(s.ha_url, s.ha_token)
    yield
    await app.state.ha.close()


app = FastAPI(title="home-hub", lifespan=lifespan)


@app.get("/api/health")
async def health() -> dict:
    try:
        ha_ok = await app.state.ha.ping()
    except httpx.HTTPError:
        ha_ok = False
    return {"ok": True, "home_assistant": ha_ok}


def _when(value: dict) -> str:
    """HA returns {"dateTime": ...} for timed events, {"date": ...} for all-day."""
    return value.get("dateTime") or value.get("date") or ""


@app.get("/api/today")
async def today() -> dict:
    s = get_settings()
    tz = ZoneInfo(s.tz)
    start = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    events = []
    for cal in s.calendar_ids:
        try:
            for e in await app.state.ha.events(cal, start, end):
                events.append(
                    {
                        "calendar": cal,
                        "title": e.get("summary", ""),
                        "start": _when(e.get("start", {})),
                        "end": _when(e.get("end", {})),
                        "all_day": "date" in e.get("start", {}),
                        "description": e.get("description") or "",
                        "location": e.get("location") or "",
                    }
                )
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"Home Assistant error for {cal}: {exc}") from exc
    events.sort(key=lambda e: (not e["all_day"], e["start"]))
    return {"date": start.date().isoformat(), "events": events}


# UI last so /api routes win.
app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
