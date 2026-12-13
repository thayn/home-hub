"""FastAPI app: serves the kitchen UI and a small JSON API."""

import logging
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import chores
from .agenda import build_agenda
from .agent import Agent, Hub, log_usage
from .agent_api import router as agent_router
from .auth import ParentLock
from .auth_api import router as auth_router
from .calendar_api import router as calendar_router
from .chores_api import now_in
from .chores_api import router as chores_router
from .config import get_settings
from .events import EventWriter
from .ha import HomeAssistant
from .household import ShoppingList, load_household
from .meals import MealPlan
from .meals_api import router as meals_router
from .recipes import Fetcher, RecipeFinder, RecipeStore
from .recipes_api import router as recipes_router
from .voice import Transcriber
from .voice_api import router as voice_router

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
    app.state.data_dir = Path("data" if s.db_file == ":memory:" else Path(s.db_file).parent)
    image_dir = app.state.data_dir / "recipes"
    app.state.recipes = RecipeStore(conn, image_dir, now=now_in(s.tz))
    app.state.meals = MealPlan(conn, app.state.recipes)
    app.state.events = EventWriter(app.state.household, app.state.ha, s.tz,
                                   today=app.state.chores.today)
    claude = None
    if s.anthropic_api_key:
        import anthropic  # only needed when the assistant is switched on

        claude = anthropic.AsyncAnthropic(api_key=s.anthropic_api_key)
    app.state.agent = _make_agent(s, conn, claude) if claude else None
    app.state.transcriber = None
    if s.voice_model and Transcriber.available():
        hh = app.state.household
        hint = [p.name for p in hh.people.values()] + [sl.name for sl in hh.lists.values()]
        app.state.transcriber = Transcriber(s.voice_model, s.voice_threads, hint)
        app.state.transcriber.start()
    app.state.recipe_finder = RecipeFinder(
        claude, s.agent_model, Fetcher(allow_private=s.recipes_allow_private), app.state.recipes,
        on_usage=lambda u: log_usage(conn, s.agent_model, u, now_in(s.tz)()),
    ) if claude else None
    yield
    await app.state.ha.close()


log = logging.getLogger("home_hub")

app = FastAPI(title="home-hub", lifespan=lifespan)
app.include_router(chores_router)
app.include_router(auth_router)
app.include_router(agent_router)
app.include_router(recipes_router)
app.include_router(meals_router)
app.include_router(calendar_router)
app.include_router(voice_router)


def _make_agent(s, conn, claude) -> Agent:
    """The assistant gets the same functions the screens use — nothing more."""
    eng = app.state.chores

    async def agenda_days(start: date, days: int) -> list[dict]:
        return (await agenda(days=days, start_day=start))["days"]

    async def all_lists() -> list[dict]:
        return (await lists())["lists"]

    async def items_of(list_id: str) -> list[dict]:
        return (await list_items(list_id))["items"]

    async def add_items(list_id: str, names: list[str]) -> None:
        for n in names:
            await add_item(list_id, NewItem(name=n))

    def kid_day(person: str) -> dict:
        eng.refresh(eng.today())
        return eng.kid_day(person, eng.today())

    meals, recipes = app.state.meals, app.state.recipes
    hub = Hub(household=app.state.household, agenda=agenda_days, lists=all_lists,
              list_items=items_of, add_items=add_items, kid_day=kid_day, now=eng.now,
              meal_days=meals.days, recipe_search=recipes.list, plan_dinner=meals.plan,
              event_plan=app.state.events.plan, event_create=app.state.events.create)
    return Agent(claude, hub, db=conn,
                 model=s.agent_model)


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
async def agenda(
    days: Annotated[int, Query(ge=1, le=42)] = 4,
    start_day: Annotated[date | None, Query(alias="start")] = None,
) -> dict:
    """Events bucketed by local day: `days` days from `start` (default today).
    42 days covers a full month grid (6 weeks)."""
    s = get_settings()
    h = app.state.household
    tz = ZoneInfo(s.tz)
    if start_day is None:
        start = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        start = datetime.combine(start_day, time(0), tzinfo=tz)
    end = start + timedelta(days=days)
    raw: dict[str, list[dict]] = {}
    unavailable: list[dict] = []
    # One calendar failing (an integration needing an update or a new sign-in) must not
    # hide the others: show what we have and say which calendar is missing.
    for cal_id, cal in h.calendars.items():
        try:
            raw[cal_id] = await app.state.ha.events(cal_id, start, end)
        except httpx.HTTPError as exc:
            log.warning("calendar %s unavailable: %s", cal_id, exc)
            unavailable.append({"id": cal_id, "name": cal.name, "error": str(exc)[:200]})
    if h.calendars and len(unavailable) == len(h.calendars):
        raise HTTPException(502, "Home Assistant didn't return any calendars: "
                                 + unavailable[0]["error"])
    return {"days": build_agenda(raw, h, start.date(), days, tz), "unavailable": unavailable}


# --- Shopping lists -------------------------------------------------------
# Only lists named in household.toml exist here. Anything else 404s before any
# call reaches Home Assistant, so excluded AnyList lists are never fetched.


def _list_or_404(list_id: str) -> ShoppingList:
    sl = app.state.household.lists.get(list_id)
    if sl is None:
        raise HTTPException(404, "No such list")
    return sl


def _item(i: dict) -> dict:
    return {"uid": i.get("uid", ""), "name": i.get("summary", ""),
            "done": i.get("status") == "completed"}


class NewItem(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ItemState(BaseModel):
    done: bool


@app.get("/api/lists")
async def lists() -> dict:
    out = []
    for sl in app.state.household.lists.values():
        try:
            items = await app.state.ha.todo_items(sl.entity_id)
            count = sum(1 for i in items if i.get("status") != "completed")
        except httpx.HTTPError:
            count = None  # list unreachable; UI still shows the chip
        out.append({"id": sl.id, "name": sl.name, "default": sl.default, "open": count})
    return {"lists": out}


@app.get("/api/lists/{list_id}/items")
async def list_items(list_id: str) -> dict:
    sl = _list_or_404(list_id)
    try:
        items = [_item(i) for i in await app.state.ha.todo_items(sl.entity_id)]
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Home Assistant error for {sl.name}: {exc}") from exc
    items.sort(key=lambda i: i["done"])  # open first, HA order otherwise
    return {"list": {"id": sl.id, "name": sl.name}, "items": items}


@app.post("/api/lists/{list_id}/items", status_code=201)
async def add_item(list_id: str, body: NewItem) -> dict:
    sl = _list_or_404(list_id)
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "Item name is empty")
    try:
        await app.state.ha.todo_add(sl.entity_id, name)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Home Assistant error for {sl.name}: {exc}") from exc
    return {"ok": True}


@app.delete("/api/lists/{list_id}/items/{uid}")
async def remove_item(list_id: str, uid: str) -> dict:
    sl = _list_or_404(list_id)
    try:
        await app.state.ha.todo_remove(sl.entity_id, uid)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Home Assistant error for {sl.name}: {exc}") from exc
    return {"ok": True}


@app.patch("/api/lists/{list_id}/items/{uid}")
async def set_item(list_id: str, uid: str, body: ItemState) -> dict:
    sl = _list_or_404(list_id)
    try:
        await app.state.ha.todo_set_done(sl.entity_id, uid, body.done)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Home Assistant error for {sl.name}: {exc}") from exc
    return {"ok": True}


class NewItems(BaseModel):
    names: list[str] = Field(min_length=1, max_length=60)


@app.post("/api/lists/{list_id}/items/bulk", status_code=201)
async def add_items_bulk(list_id: str, body: NewItems) -> dict:
    """Add several items (e.g. a week of dinner ingredients); reports how many made it."""
    sl = _list_or_404(list_id)
    names = list(dict.fromkeys(n.strip()[:200] for n in body.names if n.strip()))
    added = 0
    for n in names:
        try:
            await app.state.ha.todo_add(sl.entity_id, n)
            added += 1
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"Added {added} of {len(names)} to {sl.name}, then "
                                     f"Home Assistant failed: {exc}") from exc
    return {"ok": True, "added": added, "list": sl.name}


class Move(BaseModel):
    to: str = Field(min_length=1, max_length=80)


@app.post("/api/lists/{list_id}/items/{uid}/move")
async def move_item(list_id: str, uid: str, body: Move) -> dict:
    """Move an item to another list: add it there first, then remove it here,
    so a failure can at worst leave it on both lists, never on neither."""
    src = _list_or_404(list_id)
    dst = _list_or_404(body.to)
    if dst.id == src.id:
        raise HTTPException(422, "It's already on that list.")
    try:
        items = await app.state.ha.todo_items(src.entity_id)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Home Assistant error for {src.name}: {exc}") from exc
    item = next((i for i in items if i.get("uid") == uid), None)
    if item is None:
        raise HTTPException(404, "That item isn't on the list anymore.")
    name = item.get("summary", "")
    try:
        await app.state.ha.todo_add(dst.entity_id, name)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Couldn't add to {dst.name}: {exc}") from exc
    try:
        await app.state.ha.todo_remove(src.entity_id, uid)
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Added to {dst.name}, but couldn't remove it from {src.name}.") from exc
    return {"ok": True, "name": name, "to": dst.name}


# UI last so /api routes win.
class FreshPages(StaticFiles):
    """Pages, scripts and styles: browsers must check for a newer copy every time.

    Without this, the kiosk browser keeps old files for a while after an update and
    can run a new page against an old common.js. Checking is cheap on the LAN: an
    unchanged file answers 304 (ETag / Last-Modified)."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/", FreshPages(directory=WEB_DIR, html=True), name="web")
