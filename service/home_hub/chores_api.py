"""HTTP routes for the chore engine.

Handlers are ``async`` on purpose: they run on the event loop's single thread,
so SQLite transactions never interleave (the queries are tiny).

Identity: kid actions name the kid acting (the avatar tapped on the hub) — that
is identification, not security. Parent actions (adding, changing and signing
off chores and rewards) need an unlocked parent session: the parent draws their
pattern at ``/api/auth/unlock`` and sends the token as ``X-Hub-Session``. The
parent is taken from the session, never from the request body. Viewing needs
nothing.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .chores import ChoreEngine, ChoreError

router = APIRouter(prefix="/api/chores", tags=["chores"])


def _engine(request: Request) -> ChoreEngine:
    eng: ChoreEngine = request.app.state.chores
    eng.refresh(eng.today())  # lazy: closes past days, plans the week ahead
    return eng


def _person(request: Request, person: str) -> str:
    if person not in request.app.state.household.people:
        raise HTTPException(404, "Unknown person")
    return person


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except ChoreError as exc:
        raise HTTPException(409, str(exc)) from exc


def now_in(tz: str):
    """Household local time, naive — the engine's single clock."""
    return lambda: datetime.now(ZoneInfo(tz)).replace(tzinfo=None)


class Actor(BaseModel):
    person: str


class NewChore(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    frequency: Literal["recurring", "one_time"]
    assignment: Literal["fixed", "shared", "pool"]
    pay_type: Literal["points", "money"] = "points"
    amount: int = Field(gt=0, le=100_000)  # points, or cents
    weekdays: str = ""  # recurring: Mon=0 … Sun=6, e.g. "01234"
    due_date: date | None = None
    person: str | None = None  # fixed
    members: list[str] = []  # shared


class NewReward(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    cost: int = Field(gt=0, le=100_000)
    available_to: list[str]


class Move(BaseModel):
    person: str
    day: date


class Payout(BaseModel):
    cents: int = Field(gt=0)


def _parent(request: Request, token: str | None) -> str:
    """The unlocked parent behind this request, or 401 so the UI shows the pattern pad."""
    person = request.app.state.lock.session(token)
    if person is None:
        raise HTTPException(401, "Draw a parent pattern to do that.")
    return person


Session = Header(default=None, alias="X-Hub-Session")


# --------------------------------------------------------------- kid view / day


@router.get("/day/{person}")
async def kid_day(person: str, request: Request, day: date | None = None) -> dict:
    eng = _engine(request)
    return eng.kid_day(_person(request, person), day or eng.today())


@router.post("/assignments/{assignment_id}/done")
async def done(assignment_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    _run(eng.mark_done, assignment_id, _person(request, body.person), eng.today())
    return {"ok": True}


@router.post("/assignments/{assignment_id}/undo")
async def undo(assignment_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    _run(eng.undo_done, assignment_id, _person(request, body.person))
    return {"ok": True}


@router.post("/assignments/{assignment_id}/claim")
async def claim(assignment_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    _run(eng.claim, assignment_id, _person(request, body.person), eng.today())
    return {"ok": True}


# ------------------------------------------------------------- week chart


@router.get("/week")
async def week(request: Request, start: date | None = None,
               days: int = Query(default=7, ge=1, le=14)) -> dict:
    """Who has what each day (read-only; anyone can look)."""
    eng = _engine(request)
    return eng.week(start or eng.today(), days)


@router.post("/assignments/{assignment_id}/move")
async def move(assignment_id: int, body: Move, request: Request,
               token: str | None = Session) -> dict:
    eng = _engine(request)
    _parent(request, token)
    _run(eng.move, assignment_id, _person(request, body.person), body.day)
    return {"ok": True}


# ------------------------------------------------------------------ parents


@router.get("/approvals")
async def approvals(request: Request) -> dict:
    return _engine(request).approvals()


@router.post("/assignments/{assignment_id}/approve")
async def approve(assignment_id: int, request: Request, token: str | None = Session) -> dict:
    eng = _engine(request)
    _run(eng.approve, assignment_id, _parent(request, token))
    return {"ok": True}


@router.post("/assignments/{assignment_id}/reject")
async def reject(assignment_id: int, request: Request, token: str | None = Session) -> dict:
    eng = _engine(request)
    _run(eng.reject, assignment_id, _parent(request, token))
    return {"ok": True}


@router.get("")
async def list_chores(request: Request) -> dict:
    return {"chores": _engine(request).chores()}


@router.post("", status_code=201)
async def create_chore(body: NewChore, request: Request, token: str | None = Session) -> dict:
    eng = _engine(request)
    _parent(request, token)
    cid = _run(
        eng.add_chore, body.name, frequency=body.frequency, assignment=body.assignment,
        amount=body.amount, pay_type=body.pay_type, weekdays=body.weekdays,
        due_date=body.due_date, person=body.person, members=body.members,
    )
    return {"id": cid}


@router.delete("/{chore_id}")
async def delete_chore(chore_id: int, request: Request, token: str | None = Session) -> dict:
    eng = _engine(request)
    _parent(request, token)
    eng.deactivate_chore(chore_id)
    return {"ok": True}


@router.put("/away/{person}/{day}")
async def set_away(person: str, day: date, request: Request, away: bool = True,
                   token: str | None = Session) -> dict:
    eng = _engine(request)
    _parent(request, token)
    eng.set_away(_person(request, person), day, away)
    return {"ok": True}


@router.get("/balances")
async def balances(request: Request) -> dict:
    eng = _engine(request)
    return {k: eng.balances(k) for k in eng.roster.kids}


@router.post("/balances/{person}/payout")
async def payout(person: str, body: Payout, request: Request, token: str | None = Session) -> dict:
    eng = _engine(request)
    _run(eng.pay_out, _person(request, person), body.cents, _parent(request, token))
    return {"ok": True}


# --------------------------------------------------------------- pool library


@router.get("/pool")
async def pool_library(request: Request) -> dict:
    return {"pool": _engine(request).pool_library()}


@router.post("/pool/{chore_id}/post", status_code=201)
async def post_extra(chore_id: int, request: Request, token: str | None = Session) -> dict:
    eng = _engine(request)
    _parent(request, token)
    return {"id": _run(eng.post_pool_chore, chore_id)}


@router.delete("/pool/{chore_id}/post")
async def unpost_extra(chore_id: int, request: Request, token: str | None = Session) -> dict:
    eng = _engine(request)
    _parent(request, token)
    _run(eng.unpost_pool_chore, chore_id)
    return {"ok": True}


# ------------------------------------------------------------------- rewards


@router.get("/rewards")
async def rewards(request: Request, person: str | None = None) -> dict:
    return {"rewards": _engine(request).rewards(person)}


@router.post("/rewards", status_code=201)
async def create_reward(body: NewReward, request: Request, token: str | None = Session) -> dict:
    eng = _engine(request)
    _parent(request, token)
    return {"id": _run(eng.add_reward, body.name, body.cost, body.available_to)}


class Goal(BaseModel):
    person: str
    reward_id: int | None = None


@router.put("/goal")
async def set_goal(body: Goal, request: Request) -> dict:
    """A kid picks (or clears) the reward they're saving for. No pattern needed."""
    eng = _engine(request)
    _run(eng.set_goal, _person(request, body.person), body.reward_id)
    return {"goal": eng.goal(body.person)}


@router.post("/rewards/{reward_id}/redeem", status_code=201)
async def redeem(reward_id: int, body: Actor, request: Request) -> dict:
    eng = _engine(request)
    return {"id": _run(eng.redeem, reward_id, _person(request, body.person))}


@router.post("/redemptions/{redemption_id}/{decision}")
async def decide(redemption_id: int, decision: Literal["approve", "reject"], request: Request,
                 token: str | None = Session) -> dict:
    eng = _engine(request)
    _run(eng.decide_redemption, redemption_id, _parent(request, token), decision == "approve")
    return {"ok": True}
